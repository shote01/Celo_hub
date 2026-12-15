from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.shortcuts import get_object_or_404, redirect, render

from accounts.models import AuditLog
from accounts.permissions import admin_required

from . import services
from .forms import CategoryForm, ProductForm, ReceiveStockForm, WasteForm
from .models import Category, Product, WasteRecord


@login_required
def stock_list(request):
    """Design screen: 'Stock & expiration'. Menu items and ingredients are listed separately."""
    kind = request.GET.get("kind", "")
    q = request.GET.get("q", "").strip()
    products = Product.objects.filter(is_active=True)
    if q:
        batch_no = q.lstrip("#")
        match = Q(name__icontains=q)
        if batch_no.isdigit():
            match |= Q(batches__id=int(batch_no))
        products = products.filter(match).distinct()
    menu = products.filter(kind=Product.Kind.MENU) if kind != Product.Kind.INGREDIENT else Product.objects.none()
    ingredients = products.filter(kind=Product.Kind.INGREDIENT) if kind != Product.Kind.MENU else Product.objects.none()
    counts = {
        "all": products.count(),
        "menu": products.filter(kind=Product.Kind.MENU).count(),
        "ingredient": products.filter(kind=Product.Kind.INGREDIENT).count(),
    }
    return render(request, "inventory/stock_list.html", {
        "menu": menu, "ingredients": ingredients, "kind": kind, "q": q, "counts": counts,
        "show_menu": kind != Product.Kind.INGREDIENT, "show_ingredients": kind != Product.Kind.MENU,
    })


@login_required
def receive_stock(request):
    kind = request.GET.get("kind", "")
    form = ReceiveStockForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        batch = services.receive_stock(
            product=d["product"], quantity=d["amount"], expiry_date=d["expiry_date"], user=request.user
        )
        AuditLog.record(request.user, "Received stock", f"{d['amount']} {d['product'].unit} {d['product']} (batch #{batch.pk})")
        messages.success(request, f"Saved: {d['amount']} {d['product'].unit} of {d['product']}.")
        return redirect("inventory:stock")
    return render(request, "inventory/receive_form.html", {
        "form": form, "kind": kind if kind in Product.Kind.values else "",
    })


@login_required
def waste_list(request):
    return render(request, "inventory/waste_list.html", {"records": WasteRecord.objects.select_related("product")[:100]})


@login_required
def record_waste(request):
    form = WasteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            w = services.record_waste(product=d["product"], quantity=d["quantity"], reason=d["reason"],
                                      note=d["note"], user=request.user)
        except services.InsufficientStock as exc:
            form.add_error("quantity", str(exc))
        else:
            AuditLog.record(request.user, "Logged waste", f"{w.quantity} {w.product.unit} {w.product} = PHP {w.cost}")
            messages.success(request, f"Waste logged (PHP {w.cost}).")
            return redirect("inventory:waste")
    return render(request, "form_card.html", {
        "title": "Log waste", "form": form, "submit": "Save record", "cancel_url": "inventory:waste",
    })


# ---- product & menu management (admin) -------------------------------------
@admin_required
def product_list(request):
    kind = request.GET.get("kind", "")
    everything = Product.objects.all()
    products = everything.filter(kind=kind) if kind in Product.Kind.values else everything
    counts = {
        "all": everything.count(),
        "menu": everything.filter(kind=Product.Kind.MENU).count(),
        "ingredient": everything.filter(kind=Product.Kind.INGREDIENT).count(),
    }
    return render(request, "inventory/product_list.html", {"products": products, "kind": kind, "counts": counts})


@admin_required
def product_edit(request, pk=None):
    product = get_object_or_404(Product, pk=pk) if pk else None
    initial = None
    if not product:
        requested = request.GET.get("kind")
        initial = {"kind": requested if requested in Product.Kind.values else Product.Kind.INGREDIENT}

    data = None
    if request.method == "POST":
        data = request.POST.copy()
        if initial:  # creating: fall back to the ?kind= type if the form didn't send one
            data.setdefault("kind", initial["kind"])
    form = ProductForm(data, instance=product, initial=initial)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        AuditLog.record(request.user, "Edited product" if product else "Added product", obj.name)
        messages.success(request, f"{obj.name} {'updated' if product else 'added'}.")
        return redirect("inventory:products")

    kind = form["kind"].value() or Product.Kind.INGREDIENT
    return render(request, "inventory/product_form.html", {
        "form": form, "product": product, "kind": kind, "categories": Category.objects.all(),
    })


@admin_required
def product_delete(request, pk):
    product = get_object_or_404(Product, pk=pk)
    if request.method == "POST":
        name = product.name
        try:
            product.delete()
        except ProtectedError:  # protected by waste/sales history -> archive instead
            product.is_active = False
            product.save(update_fields=["is_active"])
            messages.info(request, f"{name} has history, so it was archived instead of deleted.")
        else:
            messages.success(request, f"{name} deleted.")
        AuditLog.record(request.user, "Removed product", name)
        return redirect("inventory:products")
    return render(request, "confirm_delete.html", {"object": product, "cancel_url": "inventory:products"})


# ---- categories (admin) -----------------------------------------------------
def _usage_counts():
    rows = Product.objects.exclude(category="").values("kind", "category").annotate(n=Count("id"))
    return {(r["kind"], r["category"]): r["n"] for r in rows}


@admin_required
def category_list(request):
    """Menu and ingredient categories side by side, with an add box on each."""
    if request.method == "POST":
        form = CategoryForm(request.POST)
        if form.is_valid():
            cat = form.save()
            AuditLog.record(request.user, "Added category", f"{cat.get_kind_display()}: {cat.name}")
            messages.success(request, f"Added \"{cat.name}\" to {cat.get_kind_display().lower()} categories.")
        else:
            messages.error(request, " ".join(e for errs in form.errors.values() for e in errs))
        return redirect(f"{request.path}#{request.POST.get('kind', '')}")
    usage = _usage_counts()
    groups = []
    for kind, label in ((Product.Kind.MENU, "Menu items"), (Product.Kind.INGREDIENT, "Ingredients")):
        cats = [{"obj": c, "count": usage.get((kind, c.name), 0)} for c in Category.objects.filter(kind=kind)]
        groups.append({"kind": kind, "label": label, "categories": cats})
    return render(request, "inventory/category_list.html", {"category_groups": groups})


@admin_required
def category_edit(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    old = cat.name
    form = CategoryForm(request.POST or None, instance=cat)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            cat = form.save()
            if cat.name != old:  # products keep the category by name, so move them too
                Product.objects.filter(kind=cat.kind, category=old).update(category=cat.name)
        AuditLog.record(request.user, "Renamed category", f"{old} -> {cat.name}")
        messages.success(request, f"Renamed \"{old}\" to \"{cat.name}\".")
        return redirect("inventory:categories")
    return render(request, "inventory/category_form.html", {
        "form": form, "category": cat, "count": cat.products().count(),
    })


@admin_required
def category_delete(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    count = cat.products().count()
    if request.method == "POST":
        with transaction.atomic():
            cat.products().update(category="")  # items stay, just uncategorized
            cat.delete()
        AuditLog.record(request.user, "Removed category", f"{cat.get_kind_display()}: {cat.name}")
        messages.success(request, f"Removed \"{cat.name}\"." + (f" {count} item{'s' if count != 1 else ''} now uncategorized." if count else ""))
        return redirect("inventory:categories")
    return render(request, "inventory/category_delete.html", {"category": cat, "count": count})

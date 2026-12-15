from django import forms

from .models import Category, Product, WasteRecord


class ProductSelect(forms.Select):
    """Product dropdown whose options carry data-kind / data-unit so the page can filter by type."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex=subindex, attrs=attrs)
        instance = getattr(value, "instance", None)
        if instance is not None:
            option["attrs"]["data-kind"] = instance.kind
            option["attrs"]["data-unit"] = instance.unit
        return option


class ReceiveStockForm(forms.Form):
    product = forms.ModelChoiceField(
        queryset=Product.objects.filter(is_active=True).order_by("name"),
        widget=ProductSelect, empty_label="Choose an item", label="Item",
    )
    amount = forms.DecimalField(min_value=0.01, max_digits=10, decimal_places=2, label="Quantity received",
                                widget=forms.NumberInput(attrs={"class": "input tabular-nums", "step": "0.01", "min": "0.01", "inputmode": "decimal",
                                                                "placeholder": "0"}))
    expiry_date = forms.DateField(required=False, label="Expiry date",
                                  widget=forms.DateInput(attrs={"type": "date"}))


class WasteForm(forms.ModelForm):
    class Meta:
        model = WasteRecord
        fields = ["product", "quantity", "reason", "note"]

    def clean(self):
        data = super().clean()
        product, qty = data.get("product"), data.get("quantity")
        if product and qty and qty > product.on_hand:
            self.add_error("quantity", f"Only {product.on_hand} {product.unit} on hand.")
        return data


class ProductForm(forms.ModelForm):
    """Adds or edits a menu item or an ingredient.

    The type (kind) is chosen when creating and locked afterwards, because sales and stock
    history are tied to it. Ingredients are never sold, so their selling price is forced to 0.
    """

    NEW_CATEGORY = "__new__"
    new_category = forms.CharField(max_length=60, required=False)

    class Meta:
        model = Product
        fields = ["kind", "name", "category", "unit", "price", "unit_cost", "reorder_level", "is_active"]
        widgets = {
            "kind": forms.RadioSelect,
            "name": forms.TextInput(attrs={"autocomplete": "off", "autofocus": True, "maxlength": 120}),
            "category": forms.TextInput(attrs={"autocomplete": "off", "maxlength": 60}),
            "price": forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
            "unit_cost": forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
            "reorder_level": forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
        }
        error_messages = {"name": {"unique": "An item with this name already exists."}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = list(Product.Kind.choices)  # drop the blank choice
        self.fields["kind"].required = True
        if self.instance.pk:
            self.fields["kind"].disabled = True  # keep the stored type when editing
        for name in ("name", "new_category", "unit"):
            self.fields[name].widget.attrs["class"] = "input"
        self.fields["price"].widget.attrs.update({"class": "input pl-7 tabular-nums", "placeholder": "0.00"})
        self.fields["unit_cost"].widget.attrs.update({"class": "input pl-7 tabular-nums", "placeholder": "0.00"})
        self.fields["reorder_level"].widget.attrs.update({"class": "input pr-14 tabular-nums", "placeholder": "0"})
        if not self.instance.pk:  # new item: leave the numbers blank rather than "0"
            for name in ("price", "unit_cost", "reorder_level"):
                self.initial.setdefault(name, None)
                if self.initial[name] == 0:
                    self.initial[name] = None
        self.fields["price"].required = False
        self.fields["unit_cost"].required = False
        self.fields["reorder_level"].required = False

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_category(self):
        return " ".join(self.cleaned_data.get("category", "").split())

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        category = data.get("category", "")
        if category == self.NEW_CATEGORY:
            new = " ".join((data.get("new_category") or "").split())
            if not new:
                self.add_error("new_category", "Enter a name for the new category.")
            else:  # reuse an existing category that only differs by capitals
                match = Category.objects.filter(kind=kind, name__iexact=new).first()
                data["category"] = match.name if match else new
        elif category and kind and not Category.objects.filter(kind=kind, name=category).exists():
            self.add_error("category", "Choose a category from the list.")
        data["unit_cost"] = data.get("unit_cost") or 0
        data["reorder_level"] = data.get("reorder_level") or 0
        if data["reorder_level"] < 0:
            self.add_error("reorder_level", "Reorder level can't be negative.")
        if kind == Product.Kind.INGREDIENT:
            data["price"] = 0
        elif kind == Product.Kind.MENU:
            price = data.get("price")
            if not price and "price" not in self.errors:
                self.add_error("price", "Enter the selling price for this menu item.")
            data["price"] = price or 0
        return data


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "kind"]
        widgets = {"name": forms.TextInput(attrs={"class": "input", "maxlength": 60, "autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = list(Product.Kind.choices)
        if self.instance.pk:
            self.fields["kind"].disabled = True

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if not name:
            raise forms.ValidationError("Enter a category name.")
        return name

    def clean(self):
        data = super().clean()
        name, kind = data.get("name"), data.get("kind")
        if name and kind:
            clash = Category.objects.filter(kind=kind, name__iexact=name).exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error("name", f"\"{name}\" already exists.")
        return data

    def validate_unique(self):  # duplicates are reported by clean() in a friendlier way
        pass

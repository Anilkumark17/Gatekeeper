import uuid
from typing import List, Optional
from cafe.menu.models import MenuCategory, MenuItem
from cafe.menu.repository import MenuRepository
from cafe.core.errors import NotFoundError, ValidationError

class MenuService:
    def __init__(self, repo: MenuRepository):
        self.repo = repo

    def create_category(self, name: str, order: int = 0) -> MenuCategory:
        if not name:
            raise ValidationError("Category name required")
        cat = MenuCategory(id=str(uuid.uuid4()), name=name, display_order=order)
        self.repo.add_category(cat)
        return cat

    def create_item(self, category_id: str, name: str, price_cents: int) -> MenuItem:
        if price_cents < 0:
            raise ValidationError("Price cannot be negative")
        if not self.repo.get_category(category_id):
            raise NotFoundError(f"Category {category_id} not found")
        item = MenuItem(id=str(uuid.uuid4()), category_id=category_id, name=name, price_cents=price_cents)
        self.repo.add_item(item)
        return item

    def get_item(self, item_id: str) -> MenuItem:
        item = self.repo.get_item(item_id)
        if not item:
            raise NotFoundError(f"Item {item_id} not found")
        return item

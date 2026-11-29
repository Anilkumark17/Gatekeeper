import pytest
from cafe.core.db import Database
from cafe.menu.repository import MenuRepository
from cafe.menu.service import MenuService

def test_menu_creation():
    db = Database()
    conn = db.connect()
    repo = MenuRepository(conn)
    service = MenuService(repo)

    cat = service.create_category("Hot Drinks", 1)
    assert cat.name == "Hot Drinks"

    item = service.create_item(cat.id, "Espresso", 350)
    assert item.name == "Espresso"
    assert item.price_cents == 350

    fetched = service.get_item(item.id)
    assert fetched.id == item.id

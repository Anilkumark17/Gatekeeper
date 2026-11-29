import pytest
from ecommerce.core.db import Database
from ecommerce.catalog.service import CatalogService
from ecommerce.search.service import SearchService

def test_catalog_and_search():
    db = Database()
    conn = db.connect()
    cat_svc = CatalogService(conn)
    search_svc = SearchService(conn)

    category = cat_svc.create_category("Electronics", "electronics")
    phone = cat_svc.create_product(category.id, "Smartphone X", "SKU-PHONE-X", 79900, "Flagship phone")
    
    prod = cat_svc.get_product(phone.id)
    assert prod.name == "Smartphone X"
    assert prod.price_cents == 79900

    results = search_svc.search_products("Smartphone")
    assert len(results) == 1
    assert results[0].id == phone.id

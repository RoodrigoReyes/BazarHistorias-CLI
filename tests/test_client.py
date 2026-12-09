import pytest
from datetime import date
from bs4 import BeautifulSoup

from bazar.client import BazarClient, table_rows


def test_table_rows_handles_headers_and_empty_table():
    html = "<table><thead><tr><th>Order</th><th>Total</th></tr></thead><tbody><tr><td>42</td><td>S/ 10</td></tr></tbody></table>"
    assert table_rows(BeautifulSoup(html, "html.parser").table) == [{"Order": "42", "Total": "S/ 10"}]
    assert table_rows(None) == []


def test_order_rejects_invalid_identifier():
    with pytest.raises(ValueError):
        BazarClient().order("../orders")


def test_expired_session_is_not_treated_as_empty(monkeypatch):
    client = BazarClient()
    monkeypatch.setattr(client, "_get", lambda *args, **kwargs: BeautifulSoup('<form class="woocommerce-form-login"></form>', "html.parser"))
    with pytest.raises(RuntimeError, match="Session is not active"):
        client.orders()


def test_cyclic_pagination_is_rejected(monkeypatch):
    client = BazarClient()
    page = BeautifulSoup('<table class="woocommerce-orders-table"></table><a class="woocommerce-button--next" href="/my-account-2/orders/">Next</a>', "html.parser")
    monkeypatch.setattr(client, "_page", lambda path: page)
    with pytest.raises(RuntimeError, match="cycle"):
        client.orders()


def test_order_filters_use_iso_dates_and_status_across_pages(monkeypatch):
    client = BazarClient()
    def page(rows, next_page=""):
        body = "".join(
            f'<tr><th>{number}</th><td class="woocommerce-orders-table__cell-order-date"><time datetime="{day}T10:00:00-05:00">{day}</time></td><td class="woocommerce-orders-table__cell-order-status">{status}</td></tr>'
            for number, day, status in rows
        )
        return BeautifulSoup(f'<table class="woocommerce-orders-table"><thead><tr><th>Order</th><th>Date</th><th>Status</th></tr></thead><tbody>{body}</tbody></table>{next_page}', "html.parser")

    pages = {
        "orders/": page([("1", "2026-01-01", "En proceso"), ("2", "2026-01-02", "Completado")], '<a class="woocommerce-button--next" href="/my-account-2/orders/page/2/">Next</a>'),
        "https://bazarhistorias.pe/my-account-2/orders/page/2/": page([("3", "2026-01-03", "EN PROCESO"), ("4", "2026-01-04", "Solicitado parcial"), ("5", "2026-01-05", "Cancelado")]),
    }
    monkeypatch.setattr(client, "_page", pages.__getitem__)
    assert [row["Order"] for row in client.orders(date(2026, 1, 1), date(2026, 1, 3), "proceso")] == ["1", "3"]
    assert [row["Order"] for row in client.orders(realized=True)] == ["1", "2", "3", "4"]
    assert len(client.orders()) == 5
    with pytest.raises(ValueError, match="Start date"):
        client.orders(date(2026, 2, 1), date(2026, 1, 1))


def test_spend_groups_totals_by_month_and_excludes_cancelled(monkeypatch):
    client = BazarClient()
    def cell(number, day, status, total):
        return (f'<tr><th>{number}</th>'
                f'<td class="woocommerce-orders-table__cell-order-date"><time datetime="{day}T10:00:00-05:00">{day}</time></td>'
                f'<td class="woocommerce-orders-table__cell-order-status">{status}</td>'
                f'<td>{total}</td></tr>')
    body = "".join([
        cell("1", "2026-01-05", "Completado", "S/ 54,10 para 2 elementos"),
        cell("2", "2026-01-20", "En proceso", "S/ 1.234,56"),
        cell("3", "2026-02-02", "Completado", "S/ 10,00"),
        cell("4", "2026-02-10", "Cancelado", "S/ 999,99"),
    ])
    page = BeautifulSoup(f'<table class="woocommerce-orders-table"><thead><tr><th>Pedido</th><th>Fecha</th><th>Estado</th><th>Total</th></tr></thead><tbody>{body}</tbody></table>', "html.parser")
    monkeypatch.setattr(client, "_page", lambda path: page)
    assert client.spend() == [
        {"Month": "2026-01", "Orders": 2, "Total": "S/ 1,288.66"},
        {"Month": "2026-02", "Orders": 1, "Total": "S/ 10.00"},
        {"Month": "Total", "Orders": 3, "Total": "S/ 1,298.66"},
    ]
    assert client.spend(realized=True) == [
        {"Month": "2026-01", "Orders": 1, "Total": "S/ 54.10"},
        {"Month": "2026-02", "Orders": 1, "Total": "S/ 10.00"},
        {"Month": "Total", "Orders": 2, "Total": "S/ 64.10"},
    ]
    assert client.spend(date_from=date(2026, 2, 1)) == [
        {"Month": "2026-02", "Orders": 1, "Total": "S/ 10.00"},
        {"Month": "Total", "Orders": 1, "Total": "S/ 10.00"},
    ]


def test_order_filter_rejects_missing_date(monkeypatch):
    client = BazarClient()
    page = BeautifulSoup('<table class="woocommerce-orders-table"><tbody><tr><td>Order</td></tr></tbody></table>', "html.parser")
    monkeypatch.setattr(client, "_page", lambda path: page)
    with pytest.raises(RuntimeError, match="missing or invalid date"):
        client.orders(date_from=date(2026, 1, 1))


def test_order_status_uses_current_status_not_tracking_history(monkeypatch):
    client = BazarClient()
    page = BeautifulSoup('''<table class="woocommerce-orders-table"><thead><tr><th>Pedido</th><th>Estado</th></tr></thead>
        <tbody><tr><th>#123</th><td class="woocommerce-orders-table__cell-order-status">
        <span class="bh-order-tracking__table-fallback">Solicitado parcial</span>
        <section><h3 class="bh-order-tracking__status">Solicitado parcial</h3><p>Completado Enviado</p>
        <div class="bh-order-tracking__step" aria-current="step"><span class="bh-order-tracking__label">Pagado</span></div></section>
        </td></tr></tbody></table>''', "html.parser")
    monkeypatch.setattr(client, "_page", lambda path: page)
    assert client.orders()[0]["Estado"] == "Solicitado parcial"
    assert client.orders()[0]["Seguimiento"] == "Pagado"
    assert len(client.orders(status="solicitado")) == 1
    assert len(client.orders(status="PARTIALLY REQUESTED")) == 1
    assert client.orders(status="completado") == []
    assert client.orders(status="completed") == []


def test_cancelled_order_without_current_tracking_is_unknown(monkeypatch):
    client = BazarClient()
    page = BeautifulSoup('''<table class="woocommerce-orders-table"><thead><tr><th>Pedido</th><th>Estado</th></tr></thead>
        <tbody><tr><th>#123</th><td class="woocommerce-orders-table__cell-order-status">
        <span class="bh-order-tracking__table-fallback">Cancelado</span>
        <div class="bh-order-tracking__step"><span class="bh-order-tracking__label">Pagado</span></div>
        </td></tr></tbody></table>''', "html.parser")
    monkeypatch.setattr(client, "_page", lambda path: page)
    assert client.orders()[0]["Seguimiento"] is None
    assert len(client.orders(status="cancelled")) == 1
    assert len(client.orders(status="canceled")) == 1


def test_search_filters_english_without_restricting_type_and_applies_options(monkeypatch):
    client = BazarClient()
    sent = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": [], "estimatedTotalHits": 0}

    def post(url, *, json, timeout):
        sent.update(json)
        return Response()

    monkeypatch.setattr(client.session, "post", post)
    result = client.search("absolute batman", "on-request", 2, 12, "newest")
    assert '(language = "Inglés")' in sent["filter"]
    assert 'type =' not in sent["filter"]
    assert all(value in sent["filter"] for value in ("on_request", "preorder", "on_request_confirm"))
    assert sent["offset"] == 12 and sent["limit"] == 12
    assert sent["sort"] == ["date_created:desc"]
    assert result["products"] == []


def test_search_rejects_invalid_options_without_request(monkeypatch):
    client = BazarClient()
    monkeypatch.setattr(client.session, "post", lambda *args, **kwargs: pytest.fail("Should not call the site"))
    with pytest.raises(ValueError):
        client.search("Batman", "other")
    with pytest.raises(ValueError):
        client.search("Batman", page=0)


def test_hc_search_combines_variants_deduplicates_and_paginates(monkeypatch):
    client = BazarClient()
    queries = []
    results = {
        "Batman HC": [{"id": 1}, {"id": 2}],
        "Batman Tapa Dura": [{"id": 1}, {"id": 3}],
    }

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            items = results[self.payload["q"]]
            start = self.payload["offset"]
            return {"hits": items[start:start + self.payload["limit"]], "estimatedTotalHits": len(items)}

    def post(url, *, json, timeout):
        queries.append(json["q"])
        return Response(json)

    monkeypatch.setattr(client.session, "post", post)
    first = client.search("Batman HC", per_page=2)
    second = client.search("Batman HC", page=2, per_page=2)
    assert [item["id"] for item in first["products"]] == [1, 2]
    assert [item["id"] for item in second["products"]] == [3]
    assert first["total"] is None
    assert set(queries) == set(results)
    all_results = client.search("Batman HC")
    assert [item["id"] for item in all_results["products"]] == [1, 2, 3]
    assert all_results["total"] == 3 and all_results["page"] is None
    with pytest.raises(ValueError, match="Date sorting"):
        client.search("Batman HC", order="newest")


def test_hardcover_search_includes_hc_and_translated_variant(monkeypatch):
    client = BazarClient()
    queries = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            items = [{"id": 1}] if self.payload["q"] != "Batman hardcover" else []
            return {"hits": items[self.payload["offset"]:], "estimatedTotalHits": len(items)}

    def post(url, *, json, timeout):
        queries.append(json["q"])
        return Response(json)

    monkeypatch.setattr(client.session, "post", post)
    assert len(client.search("Batman hardcover")["products"]) == 1
    assert set(queries) == {"Batman hardcover", "Batman HC", "Batman Tapa Dura"}


def test_search_fetches_all_pages_even_when_total_is_underestimated(monkeypatch):
    client = BazarClient()
    offsets = []

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            offset = self.payload["offset"]
            return {"hits": [{"id": i} for i in range(offset, min(offset + 200, 250))], "estimatedTotalHits": 200}

    def post(url, *, json, timeout):
        offsets.append(json["offset"])
        return Response(json)

    monkeypatch.setattr(client.session, "post", post)
    result = client.search("Batman")
    assert offsets == [0, 200, 250]
    assert len(result["products"]) == result["total"] == 250
    assert result["page"] is None


def test_product_sku_reads_span_and_skips_off_domain(monkeypatch):
    client = BazarClient()
    pages = {
        "https://bazarhistorias.pe/product/a/": '<span class="sku">76194138584602241</span>',
        "https://bazarhistorias.pe/product/b/": "<div>no code here</div>",
    }
    monkeypatch.setattr(client, "_get", lambda url: BeautifulSoup(pages[url], "html.parser"))
    assert client.product_sku("https://bazarhistorias.pe/product/a/") == "76194138584602241"
    assert client.product_sku("https://bazarhistorias.pe/product/b/") is None
    # off-domain and empty urls must not trigger a fetch (pages lookup would KeyError)
    assert client.product_sku("https://evil.example/product/a/") is None
    assert client.product_sku(None) is None


def test_search_with_sku_from_thumbnail_and_falls_back_to_page(monkeypatch):
    client = BazarClient()
    hits = [
        # the barcode is embedded in the thumbnail URL → no product page request
        {"id": 1, "title": "A", "url": "https://bazarhistorias.pe/product/a/",
         "thumbnail": "https://cdn.bazarhistorias.cl/cover/76194138584602241_w400"},
        # no barcode in the thumbnail → falls back to the product page's span.sku
        {"id": 2, "title": "B", "url": "https://bazarhistorias.pe/product/b/"},
    ]

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            offset = self.payload["offset"]
            return {"hits": hits[offset:], "estimatedTotalHits": len(hits)}

    monkeypatch.setattr(client.session, "post", lambda url, *, json, timeout: Response(json))
    fetched = []

    def fake_product_sku(url):
        fetched.append(url)
        return {"https://bazarhistorias.pe/product/b/": "75960621451800131"}.get(url)

    monkeypatch.setattr(client, "product_sku", fake_product_sku)
    enriched = client.search("Batman", with_sku=True)["products"]
    assert [product["sku"] for product in enriched] == ["76194138584602241", "75960621451800131"]
    assert fetched == ["https://bazarhistorias.pe/product/b/"]  # only B hit the page; A came from its thumbnail
    assert all("sku" not in product for product in client.search("Batman")["products"])


def test_search_fails_when_site_repeats_page(monkeypatch):
    client = BazarClient()

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": [{"id": 1}], "estimatedTotalHits": 2}

    monkeypatch.setattr(client.session, "post", lambda *args, **kwargs: Response())
    with pytest.raises(RuntimeError, match="repeated a page"):
        client.search("Batman")


def test_cart_review_parses_empty_and_items(monkeypatch):
    client = BazarClient()
    pages = [
        BeautifulSoup('<main><h1>Carrito</h1><p>Tu carrito está vacío.</p></main>', "html.parser"),
        BeautifulSoup('''
            <form class="woocommerce-cart-form">
              <tr class="woocommerce-cart-form__cart-item cart_item" data-product_id="513910">
                <td class="product-name"><a href="https://bazarhistorias.pe/item/">Amazing Spider-Man #1005</a></td>
                <td class="product-quantity"><input name="cart[abc][qty]" value="2"></td>
                <td class="product-subtotal"><span>S/ 49,00</span></td>
              </tr>
            </form>
            <div class="cart_totals"><tr class="order-total"><th>Total</th><td>S/ 49,00</td></tr></div>
        ''', "html.parser"),
    ]
    monkeypatch.setattr(client, "_page", lambda *a, **k: None)
    monkeypatch.setattr(client, "_get", lambda url: pages.pop(0))
    assert client.cart_review() == {"items": [], "total": None}
    monkeypatch.setattr(client, "product_sku", lambda url: "75960623001300531")
    assert client.cart_review() == {
        "items": [{
            "product_id": "513910", "title": "Amazing Spider-Man #1005", "quantity": 2,
            "subtotal": "S/ 49,00", "sku": "75960623001300531", "url": "https://bazarhistorias.pe/item/",
        }],
        "total": "S/ 49,00",
    }


def test_cart_review_requires_active_session(monkeypatch):
    client = BazarClient()
    def expired(*a, **k):
        raise RuntimeError("Session is not active. Run bazar auth login.")
    monkeypatch.setattr(client, "_page", expired)
    with pytest.raises(RuntimeError, match="Session is not active"):
        client.cart_review()


def test_cart_add_resolves_each_sku_and_verifies_cart(monkeypatch):
    client = BazarClient()
    products = {
        "111": {"products": [{"id": 10, "sku": "111", "title": "A", "url": "https://bazarhistorias.pe/a/", "fulfillment_mode": "preorder"}]},
        "222": {"products": [{"id": 20, "sku": "222", "title": "B", "url": "https://bazarhistorias.pe/b/", "fulfillment_mode": "physical_stock"}]},
    }
    monkeypatch.setattr(client, "search", lambda sku, with_sku=False: products[sku])
    posted = []

    class Response:
        url = "https://bazarhistorias.pe/a/"

        def raise_for_status(self):
            pass

        def json(self):
            return {"fragments": {}}

    monkeypatch.setattr(client.session, "post", lambda url, data, timeout, allow_redirects: (posted.append((url, data)) or Response()))
    saved = []
    monkeypatch.setattr("bazar.client.credentials.save_cookies", lambda cookies: saved.append(cookies))
    reviews = iter([
        {"items": [], "total": None},
        {"items": [{"sku": "111"}, {"sku": "222"}], "total": "S/ 49,00"},
    ])
    monkeypatch.setattr(client, "cart_review", lambda: next(reviews))
    result = client.cart_add(["111", "222"])
    assert [item[1] for item in posted] == [{"quantity": "1", "product_id": "10"}, {"quantity": "1", "product_id": "20"}]
    assert result["cart"]["total"] == "S/ 49,00"
    assert len(saved) == 1
    assert all(cookie["domain"].lstrip(".") == "bazarhistorias.pe" for cookie in saved[0])


def test_cart_add_skips_skus_already_in_cart(monkeypatch):
    client = BazarClient()
    monkeypatch.setattr(client, "cart_review", lambda: {"items": [{"sku": "111"}], "total": "S/ 24,50"})
    monkeypatch.setattr(client, "_save_session", lambda: None)
    monkeypatch.setattr(client, "search", lambda *args, **kwargs: pytest.fail("Already-present SKU must not be searched"))
    result = client.cart_add(["111", "111"])
    assert result["added"] == []
    assert result["skipped"] == [{"sku": "111", "reason": "already in cart"}]


def test_cart_remove_deletes_matching_sku(monkeypatch):
    client = BazarClient()
    page = BeautifulSoup('''<tr class="woocommerce-cart-form__cart-item">
        <td class="product-name"><a href="https://bazarhistorias.pe/item/">Item</a></td>
        <td class="product-remove"><a class="remove" href="https://bazarhistorias.pe/carrito/?remove_item=k1&amp;_wpnonce=n1">Remove</a></td>
    </tr>''', "html.parser")
    monkeypatch.setattr(client, "_page", lambda *a, **k: None)
    monkeypatch.setattr(client, "_get", lambda url: page)
    monkeypatch.setattr(client, "product_sku", lambda url: "111")
    monkeypatch.setattr(client, "cart_review", lambda: {"items": [], "total": None})
    monkeypatch.setattr(client, "_save_session", lambda: None)
    calls = []

    class Response:
        url = "https://bazarhistorias.pe/carrito/"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(client.session, "get", lambda url, **kwargs: (calls.append(url) or Response()))
    with pytest.raises(RuntimeError, match=r"SKU\(s\) not in cart: 222"):
        client.cart_remove(["111", "222"])
    assert calls == []
    result = client.cart_remove(["111", "111"])
    assert result["removed"] == ["111"]
    assert calls == ["https://bazarhistorias.pe/carrito/?remove_item=k1&_wpnonce=n1"]

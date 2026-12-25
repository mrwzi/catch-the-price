import pytest

from tracker.parser import find_candidates, guess_currency, make_anchor, match_anchor, parse_price, read_page


@pytest.mark.parametrize("text, expected", [
    ("$1,299.99", 1299.99),
    ("1.299,99 €", 1299.99),
    ("CA$ 49", 49.0),
    ("12,99", 12.99),
    ("1,299", 1299.0),
    ("5.69 USD", 5.69),
    (19, 19.0),
    ("free", None),
    ("", None),
    (0, None),
])
def test_parse_price(text, expected):
    assert parse_price(text) == expected


def test_guess_currency_from_domain():
    assert guess_currency("https://www.amazon.ca/item") == "CAD"
    assert guess_currency("https://www.amazon.co.uk/item") == "GBP"
    assert guess_currency("https://www.g2a.com/item") == "USD"


def test_structured_data_wins():
    html = """<html><head><title>Headphones</title>
      <script type="application/ld+json">{"@type":"Product","offers":{"price":"129.99","priceCurrency":"CAD"}}</script>
      </head><body>Was $199.99 now on sale. In stock</body></html>"""
    info = read_page(html, "https://shop.example.ca/p")
    assert (info["price"], info["currency"], info["method"]) == (129.99, "CAD", "structured data")
    assert info["in_stock"] is True


def test_plain_dollar_uses_shop_country():
    info = read_page("<html><body><span class='price'>$24.50</span></body></html>", "https://store.example.ca/x")
    assert (info["price"], info["currency"]) == (24.50, "CAD")


G2A_STYLE = """<html><head><title>Key - GLOBAL - Cheap - G2A.COM!</title></head><body>
  <div>Price with Plus Premium {plus} USD Save 0.43 USD with Plus Premium</div>
  <div>Price {normal} USD Buy now</div>
  <div>Other offers <s>110.35 USD</s> 6.40 USD</div></body></html>"""


def test_title_suffix_is_removed():
    assert read_page(G2A_STYLE.format(plus="5.69", normal="6.12"))["title"] == "Key - GLOBAL"


def test_user_pick_follows_the_same_price_after_it_changes():
    before = read_page(G2A_STYLE.format(plus="5.69", normal="6.12"))
    index = [c["raw"] for c in before["candidates"]].index("6.12 USD")
    anchor = make_anchor(before["candidates"][index], index)

    after = read_page(G2A_STYLE.format(plus="4.60", normal="4.99"), anchor=anchor)
    assert (after["price"], after["method"]) == (4.99, "your pick")


def test_candidates_keep_context():
    found = find_candidates("Regular price $20.00 Sale price $15.00")
    assert [c["value"] for c in found] == [20.0, 15.0]
    assert found[1]["before"].endswith("Sale price")


def test_no_match_when_page_is_different():
    anchor = {"before": "price with plus premium", "after": "save # usd", "index": 0}
    assert match_anchor(find_candidates("Total $9.99"), anchor) is None


def test_block_page_is_detected():
    info = read_page("<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>")
    assert info["blocked"] is True and info["price"] is None


@pytest.mark.parametrize("availability, expected", [
    ("https://schema.org/InStock", True),
    ("https://schema.org/OutOfStock", False),
    ("http://schema.org/PreOrder", True),
    ("SoldOut", False),
])
def test_stock_from_structured_data(availability, expected):
    html = ('<script type="application/ld+json">{"@type":"Product","offers":{"price":"10",'
            f'"priceCurrency":"USD","availability":"{availability}"}}}}</script><body>Add to cart</body>')
    assert read_page(html)["in_stock"] is expected


def test_nested_aggregate_offers():
    html = ('<script type="application/ld+json">{"@type":"Product","offers":{"@type":"AggregateOffer",'
            '"offers":[{"price":"7.25","priceCurrency":"EUR"}]}}</script>')
    assert (read_page(html)["price"], read_page(html)["currency"]) == (7.25, "EUR")


def test_amazon_sale_uses_selected_current_offer_not_old_or_other_variant():
    html = """<html><head><title>ESP32 boards</title>
      <script type="application/ld+json">{"@type":"Product","offers":{"price":"19.99","priceCurrency":"CAD"}}</script>
      <meta property="product:price:amount" content="19.99">
      </head><body>
      <div id="corePriceDisplay_desktop_feature_div">
        <span class="basisPrice"><span class="a-price a-text-price"><span class="a-offscreen">$19.99</span></span></span>
        <span class="priceToPay"><span class="a-price"><span class="a-offscreen">$17.99</span></span></span>
      </div>
      <div id="variation_size_name"><span>2 pcs $17.99</span><span>3 pcs $24.99</span></div>
      </body></html>"""
    result = read_page(html, "https://www.amazon.ca/item/dp/example?th=1")
    assert (result["price"], result["currency"], result["method"]) == (17.99, "CAD", "Amazon current offer")
    assert (result["list_price"], result["discount_pct"]) == (19.99, 10.0)


def test_amazon_old_price_is_not_saved_when_current_offer_is_missing():
    html = """<html><body><div id="corePrice_feature_div">
      <span class="basisPrice"><span class="a-price a-text-price"><span class="a-offscreen">$19.99</span></span></span>
      </div><div id="variation_size_name">3 pcs $24.99</div></body></html>"""
    result = read_page(html, "https://www.amazon.ca/item/dp/example")
    assert result["price"] is None


def test_generic_sale_element_skips_struck_old_price():
    html = '<html><body><div class="price"><del><span class="amount">$19.99</span></del><ins><span class="amount">$17.99</span></ins></div></body></html>'
    assert read_page(html, "https://shop.example.ca/item")["price"] == 17.99


def test_crossed_out_price_alone_is_not_a_current_quote():
    html = '<html><body><div class="price"><del>$19.99</del></div><span>Currently unavailable</span></body></html>'
    assert read_page(html, "https://shop.example.ca/item")["price"] is None

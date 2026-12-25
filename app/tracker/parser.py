"""Reads a product page: title, price, currency, stock and every price-looking number on it.

For Amazon, the selected item's visible current offer wins over list prices,
structured data and prices shown for other variants. Other pages use the user's
pick, structured data, meta tags, visible price elements, then page text.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

try:
    import lxml  # noqa: F401  faster parser, optional
    PARSER = "lxml"
except ImportError:
    PARSER = "html.parser"

CURRENCY_TOKEN = r"(?:US\$|CA\$|C\$|AU\$|A\$|R\$|\$|€|£|¥|₹|zł|USD|CAD|EUR|GBP|AUD|PLN|INR)"
AMOUNT = r"\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE_RE = re.compile(rf"{CURRENCY_TOKEN}\s?(?:{AMOUNT})|(?:{AMOUNT})\s?{CURRENCY_TOKEN}")

SYMBOL_TO_CODE = {"US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD", "R$": "BRL",
                  "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "zł": "PLN"}
DOMAIN_CURRENCY = {".ca": "CAD", ".co.uk": "GBP", ".uk": "GBP", ".com.au": "AUD", ".au": "AUD",
                   ".in": "INR", ".de": "EUR", ".fr": "EUR", ".it": "EUR", ".es": "EUR", ".nl": "EUR"}

PRICE_SELECTORS = [
    "#corePrice_feature_div .priceToPay .a-offscreen", "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
    "#priceblock_dealprice", "#priceblock_ourprice",
    "[itemprop=price]", "[data-testid*=price]", "[data-automation*=price]", "[data-locator*=price]",
    ".price-current", ".sale-price", ".current-price", ".price ins .amount",
    ".product-price", ".price .amount", ".price",
]
BLOCK_WORDS = ("just a moment", "attention required", "access denied", "are you a robot",
               "verify you are human", "captcha", "pardon our interruption", "request blocked")


# ---------------------------------------------------------------- numbers and currencies

def parse_price(value) -> float | None:
    """'$1,299.99', '1.299,99 €', 'CA$ 49', 12 -> float, or None if it isn't a sensible price."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if 0 < value < 10_000_000 else None
    digits = re.sub(r"[^\d.,]", "", str(value))
    if not digits:
        return None
    if "," in digits and "." in digits:  # the last separator is the decimal one
        if digits.rfind(",") > digits.rfind("."):
            digits = digits.replace(".", "").replace(",", ".")
        else:
            digits = digits.replace(",", "")
    elif "," in digits:  # '12,99' is decimal, '1,299' is thousands
        decimal = len(digits.rsplit(",", 1)[1]) in (1, 2)
        digits = digits.replace(",", ".") if decimal else digits.replace(",", "")
    elif digits.count(".") > 1:
        digits = digits.replace(".", "")
    try:
        number = float(digits)
    except ValueError:
        return None
    return number if 0 < number < 10_000_000 else None


def guess_currency(url: str) -> str:
    """A plain '$' means CAD on a .ca shop, USD on most others."""
    host = urlparse(url).hostname or ""
    for ending, code in DOMAIN_CURRENCY.items():
        if host.endswith(ending):
            return code
    return "USD"


def currency_of(text: str, url: str = "") -> str:
    match = re.search(CURRENCY_TOKEN, text or "")
    if not match:
        return guess_currency(url) if url else ""
    token = match.group()
    if token == "$":
        return guess_currency(url) if url else "USD"
    return SYMBOL_TO_CODE.get(token, token)


# ---------------------------------------------------------------- price choices and the user's pick

def _shape(text: str) -> str:
    """Words around a price with the numbers blanked, so it still matches after the price changes."""
    return re.sub(r"\d[\d.,\s]*", "#", text.lower()).strip()


def find_candidates(text: str, limit: int = 40) -> list[dict]:
    """Every price-looking amount in the text, with the words before and after it."""
    found, seen = [], set()
    for match in PRICE_RE.finditer(text):
        value = parse_price(match.group())
        if not value:
            continue
        before = text[max(0, match.start() - 45):match.start()].strip()
        after = text[match.end():match.end() + 30].strip()
        key = (value, _shape(before)[-25:])
        if key in seen:
            continue
        seen.add(key)
        found.append({"value": value, "raw": match.group().strip(), "before": before, "after": after})
        if len(found) >= limit:
            break
    return found


def make_anchor(candidate: dict, index: int) -> dict:
    return {"before": _shape(candidate["before"])[-35:], "after": _shape(candidate["after"])[:20], "index": index}


def match_anchor(candidates: list[dict], anchor: dict | None, min_score: float = 0.55) -> dict | None:
    """Find the price the user picked before, by comparing the words around each price."""
    if not anchor or not candidates:
        return None

    def score(i_c):
        i, c = i_c
        before = difflib.SequenceMatcher(None, _shape(c["before"])[-35:], anchor["before"]).ratio()
        after = difflib.SequenceMatcher(None, _shape(c["after"])[:20], anchor["after"]).ratio()
        return before * 0.7 + after * 0.3 - abs(i - anchor.get("index", i)) * 0.01

    best_index, best = max(enumerate(candidates), key=score)
    return best if score((best_index, best)) >= min_score else None


# ---------------------------------------------------------------- structured sources

def _json_ld_offers(soup):
    """Every 'offer' in the page's schema.org data (where shops publish price and stock for Google)."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            stack = [json.loads(tag.string or "")]
        except (json.JSONDecodeError, TypeError):
            continue
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                stack.extend(v for k, v in item.items() if k in ("@graph", "mainEntity", "hasVariant"))
                offers = item.get("offers")
                for offer in offers if isinstance(offers, list) else [offers]:
                    if isinstance(offer, dict):
                        yield offer
                        if isinstance(offer.get("offers"), (list, dict)):  # AggregateOffer with nested offers
                            stack.append({"offers": offer["offers"]})


def _price_from_json_ld(soup) -> tuple[float | None, str]:
    for offer in _json_ld_offers(soup):
        price = parse_price(offer.get("price") or offer.get("lowPrice"))
        if price:
            return price, offer.get("priceCurrency", "")
    return None, ""


def _price_from_meta(soup) -> tuple[float | None, str]:
    for attrs in ({"property": "product:price:amount"}, {"property": "og:price:amount"}, {"itemprop": "price"}):
        tag = soup.find("meta", attrs=attrs)
        price = parse_price(tag.get("content")) if tag else None
        if price:
            cur = (soup.find("meta", attrs={"property": "product:price:currency"})
                   or soup.find("meta", attrs={"itemprop": "priceCurrency"}))
            return price, cur.get("content", "") if cur else ""
    return None, ""


def _price_from_elements(soup) -> tuple[float | None, str]:
    for selector in PRICE_SELECTORS:
        for element in soup.select(selector)[:3]:
            if _is_old_price(element):
                continue
            raw = element.get("content") or _visible_text(element)
            match = PRICE_RE.search(raw) or re.search(AMOUNT, raw)
            price = parse_price(match.group()) if match else None
            if price:
                return price, raw
    return None, ""


def _is_old_price(element) -> bool:
    """Ignore crossed-out/list prices, including prices nested inside them."""
    for node in [element, *list(element.parents)[:4]]:
        if node.name in ("del", "s", "strike"):
            return True
        marker = " ".join([node.get("id", ""), *node.get("class", [])]).lower()
        if any(word in marker for word in ("a-text-price", "a-text-strike", "basisprice", "listprice", "old-price", "was-price", "price-was", "priceperunit")):
            return True
    return False


def _amazon_current_price(soup) -> tuple[float | None, str]:
    """Selected Amazon offer only: never a list price or another variant tile."""
    selectors = (
        "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
        "#corePrice_feature_div .priceToPay .a-offscreen",
        "#apex_desktop .priceToPay .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
        "#corePrice_feature_div .a-price .a-offscreen",
        "#apex_desktop .a-price .a-offscreen",
        "#priceblock_dealprice", "#priceblock_ourprice",
    )
    for selector in selectors:
        for element in soup.select(selector):
            if _is_old_price(element):
                continue
            raw = element.get("content") or element.get_text(" ", strip=True)
            match = PRICE_RE.search(raw)
            price = parse_price(match.group()) if match else None
            if price:
                return price, raw
    return None, ""


def _amazon_has_comparison_price(soup) -> bool:
    return any(soup.select(f"{root} .basisPrice, {root} .a-text-price, {root} del, {root} s")
               for root in ("#corePriceDisplay_desktop_feature_div", "#corePrice_feature_div", "#apex_desktop"))


def _amazon_list_price(soup, current: float) -> float | None:
    """Comparison price attached to the selected offer, never a variant tile."""
    selectors = (
        "#corePriceDisplay_desktop_feature_div .basisPrice .a-offscreen",
        "#corePrice_feature_div .basisPrice .a-offscreen",
        "#apex_desktop .basisPrice .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-text-price .a-offscreen",
        "#corePrice_feature_div .a-text-price .a-offscreen",
        "#apex_desktop .a-text-price .a-offscreen",
    )
    for selector in selectors:
        for element in soup.select(selector):
            raw = element.get_text(" ", strip=True)
            match = PRICE_RE.search(raw)
            price = parse_price(match.group()) if match else None
            if price and price > current:
                return price
    return None


# ---------------------------------------------------------------- page reading

def _title(soup) -> str:
    og = soup.find("meta", property="og:title")
    title = (og.get("content") if og else None) or (soup.title.get_text(strip=True) if soup.title else "")
    # drop shop name suffixes like " - Cheap - G2A.COM!" or " | Amazon.ca"
    title = re.sub(r"\s*[-|–]\s*(Cheap\s*-\s*)?[\w.]+\.(com|ca|co\.uk|de)!?\s*$", "", title, flags=re.I)
    return (title.strip() or "Unknown product")[:120]


def _visible_text(soup) -> str:
    copy = BeautifulSoup(str(soup), PARSER)
    for tag in copy(["script", "style", "noscript", "svg", "template", "del", "s", "strike"]):
        tag.decompose()
    return re.sub(r"\s+", " ", copy.get_text(" ", strip=True))


IN_STOCK = ("instock", "in stock", "instoreonly", "onlineonly", "limitedavailability", "preorder", "presale")
OUT_OF_STOCK = ("outofstock", "out of stock", "soldout", "sold out", "discontinued", "currently unavailable")


def _stock(soup, text: str) -> bool | None:
    """True / False / None (unknown). Structured data first, then meta tags, then page wording."""
    declared = [str(o.get("availability", "")) for o in _json_ld_offers(soup) if o.get("availability")]
    for tag in soup.select('[itemprop=availability], meta[property="product:availability"], meta[property="og:availability"]'):
        declared.append(tag.get("href") or tag.get("content") or tag.get_text(strip=True))
    for value in (v.lower().rsplit("/", 1)[-1] for v in declared):
        if any(k in value for k in OUT_OF_STOCK):
            return False
        if any(k in value for k in IN_STOCK):
            return True

    lowered = text.lower()
    if any(k in lowered for k in ("out of stock", "sold out", "currently unavailable", "no longer available")):
        return False
    if any(k in lowered for k in ("in stock", "add to cart", "add to basket", "buy now")):
        return True
    return None


def is_block_page(html: str) -> bool:
    head = html[:5000].lower()
    return any(word in head for word in BLOCK_WORDS)


def read_page(html: str, url: str = "", anchor: dict | None = None) -> dict:
    """Everything the tracker needs from one page."""
    soup = BeautifulSoup(html, PARSER)
    text = _visible_text(soup)
    candidates = find_candidates(text)

    price, currency, method = None, "", ""
    list_price = discount_pct = None
    host = (urlparse(url).hostname or "").lower()
    is_amazon = "amazon" in host.split(".")
    comparison_only = False
    if is_amazon:
        price, hint = _amazon_current_price(soup)
        if price:
            currency, method = currency_of(hint, url), "Amazon current offer"
            list_price = _amazon_list_price(soup, price)
            if list_price:
                discount_pct = round((list_price - price) / list_price * 100, 1)
        else:
            comparison_only = _amazon_has_comparison_price(soup)

    picked = None if is_amazon else match_anchor(candidates, anchor)
    if picked:
        price, currency, method = picked["value"], currency_of(picked["raw"], url), "your pick"
    if not price and not comparison_only:
        for finder, name in ((_price_from_json_ld, "structured data"), (_price_from_meta, "meta tags"),
                             (_price_from_elements, "page element")):
            price, hint = finder(soup)
            if price:
                currency = hint if re.fullmatch(r"[A-Z]{3}", hint or "") else currency_of(hint, url)
                method = name
                break
    if not price and candidates and not comparison_only:
        first = candidates[0]
        price, currency, method = first["value"], currency_of(first["raw"], url), "first price on page"

    return {
        "title": _title(soup),
        "price": price,
        "currency": (currency or guess_currency(url)).upper() if price else "",
        "method": method,
        "list_price": list_price,
        "discount_pct": discount_pct,
        "in_stock": _stock(soup, text),
        "candidates": candidates,
        "blocked": not price and is_block_page(html),
        "fingerprint": hashlib.sha256(text.encode()).hexdigest()[:16],
    }

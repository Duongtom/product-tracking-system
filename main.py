import json
import os
import time
import requests
import unicodedata
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

MIN_RATIO = 0.5
MAX_PAGES = 20
REQUEST_DELAY_SECONDS = 1
EVENTS_PER_MESSAGE = 10
USER_AGENT = "ProductTrackingSystem/1.0 (+https://github.com/Duongtom/product-tracking-system)"

# We only watch JB Hi-Fi. It runs on Shopify but disables per-collection
# products.json, so we fetch through its UCP catalogue search (the agent API
# documented at https://www.jbhifi.com.au/agents.md).
# The search term is configurable: set SEARCH_TERM (for example in the workflow
# or a local .env file). It defaults to "pokemon".
SEARCH_TERM = os.getenv("SEARCH_TERM", "pokemon").strip().lower()

SOURCES = [
    {
        "id": "jbhifi",
        "name": "JB Hi-Fi",
        "base_url": "https://www.jbhifi.com.au",
        "query": SEARCH_TERM,
    },
]

# JB Hi-Fi exposes the Universal Commerce Protocol (UCP) for agents. We call its
# catalogue-search tool over MCP (a JSON-RPC endpoint). The "profile" just has to
# be a reachable URL that declares a UCP version; the store's own public profile
# satisfies that with no extra hosting.
JBHIFI_UCP_ENDPOINT = "https://www.jbhifi.com.au/api/ucp/mcp"
JBHIFI_UCP_PROFILE = "https://www.jbhifi.com.au/.well-known/ucp"
UCP_PAGE_SIZE = 250

# The search already scopes results to the search term; we keep only titles that
# really mention it (drops the odd unrelated item the search ranks at the tail).
# "pokemon" also matches "Pokémon" because we strip accents before comparing.
# EXCLUDE_KEYWORDS is empty on purpose: alert on every matching product.
KEYWORDS = [SEARCH_TERM]
EXCLUDE_KEYWORDS = []


def strip_accents(text):
    decomposed = unicodedata.normalize("NFD", text)
    result = ""
    for char in decomposed:
        if not unicodedata.combining(char):
            result = result + char
    return result


def matches_keywords(title, keywords=None, exclude=None):
    keywords = KEYWORDS if keywords is None else keywords
    exclude = EXCLUDE_KEYWORDS if exclude is None else exclude
    clean = strip_accents(title).lower()
    for keyword in exclude:
        if strip_accents(keyword).lower() in clean:
            return False
    for keyword in keywords:
        if strip_accents(keyword).lower() in clean:
            return True
    return False


def ucp_read_result(response):
    # MCP may answer as plain JSON or as a text/event-stream; handle both.
    text = response.text
    if text.lstrip().startswith(("event:", "data:")):
        for line in text.splitlines():
            if line.startswith("data:"):
                text = line[len("data:"):].strip()
                break
    envelope = json.loads(text)
    if "error" in envelope:
        raise RuntimeError(envelope["error"].get("message", "UCP error"))
    # The tool result is itself a JSON string inside the MCP content.
    return json.loads(envelope["result"]["content"][0]["text"])


def ucp_search(query, cursor):
    pagination = {"limit": UCP_PAGE_SIZE}
    if cursor:
        pagination["cursor"] = cursor
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "search_catalog",
            "arguments": {
                "meta": {"ucp-agent": {"profile": JBHIFI_UCP_PROFILE}},
                "catalog": {
                    "query": query,
                    "pagination": pagination,
                    "context": {"address_country": "AU", "currency": "AUD"},
                },
            },
        },
    }
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    # Respect the rate-limit guidance in JB Hi-Fi's agents.md: back off on 429.
    for attempt in range(5):
        response = requests.post(
            JBHIFI_UCP_ENDPOINT, json=payload, headers=headers, timeout=30
        )
        if response.status_code == 429:
            wait = response.headers.get("Retry-After")
            time.sleep(int(wait) if wait and wait.isdigit() else 2 ** attempt)
            continue
        response.raise_for_status()
        return ucp_read_result(response)
    raise RuntimeError("rate limited by JB Hi-Fi after several retries")


def fetch_jbhifi(source):
    products = []
    cursor = None
    for page in range(1, MAX_PAGES + 1):
        result = ucp_search(source["query"], cursor)
        for product in result.get("products", []):
            variants = product.get("variants")
            if not variants:
                continue
            variant = variants[0]
            cents = variant.get("price", {}).get("amount")
            available = variant.get("availability", {}).get("available", False)
            # Reshape into the same structure the Shopify products use, so the
            # rest of the program treats every source the same way.
            products.append({
                "id": product["id"],
                "title": product["title"],
                "handle": product["handle"],
                "variants": [{
                    "price": "%.2f" % (cents / 100) if cents is not None else "0.00",
                    "available": available,
                }],
            })
        time.sleep(REQUEST_DELAY_SECONDS)
        pagination = result.get("pagination", {})
        cursor = pagination.get("cursor")
        if not pagination.get("has_next_page") or not cursor:
            break
    else:
        print(f"WARNING: hit page limit on {source['name']}")
    return products


def fetch_products(source):
    return fetch_jbhifi(source)


def load_previous():
    if os.path.exists("state.json"):
        with open("state.json") as f:
            return json.load(f)
    return {}


def looks_broken(current, previous):
    if not previous:
        return False
    if not current:
        return True
    return len(current) < len(previous) * MIN_RATIO


def send_telegram(text):
    api_url = "https://api.telegram.org/bot" + TELEGRAM_BOT_TOKEN + "/sendMessage"
    api_response = requests.post(
        api_url,
        data={"chat_id": TELEGRAM_CHAT_ID, "text": text},
        timeout=15,
    )
    if api_response.status_code != 200:
        print("Telegram failed:", api_response.status_code)
        return False
    return True


def send_events(events):
    all_sent = True
    for start in range(0, len(events), EVENTS_PER_MESSAGE):
        chunk = events[start:start + EVENTS_PER_MESSAGE]
        if not send_telegram("\n\n".join(chunk)):
            all_sent = False
    return all_sent


def describe(kind, item):
    return f"{kind} [{item['source']}]\n{item['title']}\n${item['price']}\n{item['url']}"


def to_items(source, products):
    """Keep matching products and reshape them as {key: item} for comparison."""
    items = {}
    for product in products:
        if not matches_keywords(product["title"]):
            continue
        variant = product["variants"][0]
        key = f"{source['id']}:{product['id']}"
        items[key] = {
            "source": source["name"],
            "title": product["title"],
            "price": variant["price"],
            "available": variant["available"],
            "url": f"{source['base_url']}/products/{product['handle']}",
        }
    return items


def find_events(current, previous):
    """Compare this run with the saved state and list NEW and BACK IN STOCK alerts.

    A product can only be "new" relative to a source we have seen before. When a
    source appears for the first time, its products are remembered without an
    alert, so adding a source never sends hundreds of "NEW" messages at once."""
    events = []
    previous_sources = {key.split(":", 1)[0] for key in previous}
    for key, current_item in current.items():
        if key.split(":", 1)[0] not in previous_sources:
            continue
        if key not in previous:
            events.append(describe("NEW", current_item))
        elif not previous[key]["available"] and current_item["available"]:
            events.append(describe("BACK IN STOCK", current_item))
    return events


def main():
    current = {}
    failed_sources = []

    for source in SOURCES:
        try:
            products = fetch_products(source)
        except Exception as error:
            print(f"FAILED {source['name']}: {error}")
            failed_sources.append(source["name"])
            continue
        items = to_items(source, products)
        current.update(items)
        print(f"{source['name']}: fetched {len(products)}, matched {len(items)}")

    previous = load_previous()
    should_save = True

    if failed_sources:
        warning = f"HEALTH: sources failed: {', '.join(failed_sources)}. State not saved."
        print(warning)
        send_telegram(warning)
        should_save = False
    elif looks_broken(current, previous):
        warning = f"HEALTH: got {len(current)} products, expected around {len(previous)}. State not saved."
        print(warning)
        send_telegram(warning)
        should_save = False
    elif not previous:
        print(f"First run - remembering {len(current)} products. No alerts.")
    else:
        events = find_events(current, previous)
        for event in events:
            print(event.replace("\n", " | "))
        print(f"Done. {len(events)} events.")
        if events:
            should_save = send_events(events)

    if should_save:
        with open("state.json", "w") as f:
            json.dump(current, f, indent=2, ensure_ascii=False)
    else:
        print("State not saved - will retry next run")


if __name__ == "__main__":
    main()

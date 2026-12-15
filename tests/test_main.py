import json

import main

SOURCE = {"id": "jbhifi", "name": "JB Hi-Fi", "base_url": "https://www.jbhifi.com.au"}


def product(pid, title, available=True, price="9.99"):
    return {"id": pid, "title": title, "handle": f"item-{pid}",
            "variants": [{"price": price, "available": available}]}


def item(title="Pokemon Booster", available=True):
    return {"source": "JB Hi-Fi", "title": title, "price": "9.99",
            "available": available, "url": "https://www.jbhifi.com.au/products/x"}


def test_strip_accents():
    assert main.strip_accents("Pokémon") == "Pokemon"


def test_matches_keywords_ignores_accents_and_case():
    assert main.matches_keywords("POKÉMON TCG Booster", keywords=["pokemon"], exclude=[])


def test_matches_keywords_respects_exclude_list():
    assert not main.matches_keywords("Pokemon plush", keywords=["pokemon"], exclude=["plush"])


def test_to_items_keeps_only_matching_titles(monkeypatch):
    monkeypatch.setattr(main, "KEYWORDS", ["pokemon"])
    items = main.to_items(SOURCE, [product(1, "Pokemon Booster"), product(2, "USB cable")])
    assert list(items) == ["jbhifi:1"]
    assert items["jbhifi:1"]["url"] == "https://www.jbhifi.com.au/products/item-1"


def test_looks_broken_when_far_fewer_products():
    previous = {f"jbhifi:{i}": item() for i in range(10)}
    assert main.looks_broken({"jbhifi:1": item()}, previous)
    assert not main.looks_broken(dict(list(previous.items())[:6]), previous)


def test_looks_broken_on_first_run_is_false():
    assert not main.looks_broken({}, {})


def test_find_events_new_and_back_in_stock():
    previous = {"jbhifi:1": item(available=False), "jbhifi:2": item()}
    current = {"jbhifi:1": item(available=True), "jbhifi:2": item(), "jbhifi:3": item("New set")}
    events = main.find_events(current, previous)
    assert len(events) == 2
    assert events[0].startswith("BACK IN STOCK")
    assert events[1].startswith("NEW")


def test_find_events_skips_sources_seen_for_the_first_time():
    previous = {"jbhifi:1": item()}
    current = {"jbhifi:1": item(), "ebgames:9": item("Another store")}
    assert main.find_events(current, previous) == []


class FakeResponse:
    def __init__(self, text):
        self.text = text


def test_ucp_read_result_handles_plain_json_and_event_stream():
    inner = {"products": [{"id": "1"}]}
    envelope = json.dumps({"result": {"content": [{"text": json.dumps(inner)}]}})
    assert main.ucp_read_result(FakeResponse(envelope)) == inner
    assert main.ucp_read_result(FakeResponse("event: message\ndata: " + envelope)) == inner

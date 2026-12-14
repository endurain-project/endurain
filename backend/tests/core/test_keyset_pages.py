"""Tests for the shared keyset page iterator."""

import core.pagination as core_pagination


def _fetcher(rows: list[int], limit: int, calls: list[int | None]):
    def fetch(after: int | None) -> list[int]:
        calls.append(after)
        return [row for row in rows if after is None or row > after][:limit]

    return fetch


def test_yields_every_page_and_stops_on_an_empty_fetch() -> None:
    calls: list[int | None] = []
    pages = list(core_pagination.iter_keyset_pages(_fetcher([1, 2, 3, 4, 5], 2, calls), lambda row: row))
    assert pages == [[1, 2], [3, 4], [5]]
    assert calls == [None, 2, 4, 5]


def test_yields_nothing_for_an_empty_scan() -> None:
    assert list(core_pagination.iter_keyset_pages(_fetcher([], 2, []), lambda row: row)) == []


def test_leaving_early_fetches_no_further_page() -> None:
    calls: list[int | None] = []
    for _page in core_pagination.iter_keyset_pages(_fetcher([1, 2, 3, 4], 2, calls), lambda row: row):
        break
    assert calls == [None]


def test_a_page_shorter_than_the_page_size_ends_the_scan_without_another_fetch() -> None:
    calls: list[int | None] = []
    pages = list(core_pagination.iter_keyset_pages(_fetcher([1, 2, 3], 2, calls), lambda row: row, page_size=2))
    assert pages == [[1, 2], [3]]
    assert calls == [None, 2]

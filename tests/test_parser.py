"""Tests of reading the web library's pages."""

from datetime import date

import pytest
from bs4 import BeautifulSoup

from custom_components.helmet import parser
from custom_components.helmet.parser import HoldStatus

from . import count_strong_reads, fixture


def test_login_form_fills_hidden_fields_and_picks_helmet() -> None:
    form = parser.login_form(fixture("login.html"), "https://helmet.finna.fi/MyResearch/UserLogin", "helmet")

    assert form is not None
    assert form.action == "https://helmet.finna.fi/MyResearch/Home"
    assert form.fields == {
        "target": "helmet",
        "username": "",
        "password": "",
        "auth_method": "MultiILS",
        "csrf": "abc123csrf",
        "processLogin": "Login",
    }


def test_login_form_missing() -> None:
    assert parser.login_form(fixture("loans.html"), "https://x", "helmet") is None


def test_login_page_and_errors() -> None:
    assert parser.is_login_page(fixture("login.html"))
    assert not parser.is_login_page(fixture("loans.html"))
    assert parser.page_error(fixture("login.html")) is None

    invalid = parser.page_error(fixture("login_invalid.html"))
    assert invalid == "Invalid Patron Login"
    assert parser.is_invalid_login(invalid)

    unavailable = parser.page_error(fixture("login_unavailable.html"))
    assert unavailable is not None
    assert not parser.is_invalid_login(unavailable)
    assert not parser.is_invalid_login("Invalid CSRF token")


def test_loans() -> None:
    loans = parser.parse_loans(fixture("loans.html"))

    assert [loan.title for loan in loans] == ["Muumipeikko ja pyrstötähti", "Tuntematon sotilas", "Ronja Ryövärintytär"]
    first, second, third = loans
    assert first.due_date == date(2026, 10, 22)
    assert first.renewals_remaining == 4
    assert first.renew_id == "i1001|b2001"
    assert first.renewable

    assert second.due_date == date(2026, 10, 9)
    assert second.renewals_remaining == 0
    assert not second.renewable
    assert second.overdue(date(2026, 10, 16))
    assert not first.overdue(date(2026, 10, 16))

    assert third.renewals_remaining is None
    assert third.renewable


def test_no_loans() -> None:
    assert parser.parse_loans(fixture("loans_empty.html")) == []


def test_holds() -> None:
    available, in_transit, waiting = parser.parse_holds(fixture("holds.html"))

    assert available.title == "Harry Potter ja viisasten kivi"
    assert available.status is HoldStatus.AVAILABLE
    assert available.pickup_location == "Oodi"
    assert available.pickup_by == date(2026, 10, 23)
    assert available.pickup_number == "42"
    assert available.expires == date(2027, 4, 1)

    assert in_transit.status is HoldStatus.IN_TRANSIT
    assert in_transit.pickup_location == "Kallio"
    assert in_transit.pickup_by is None

    assert waiting.status is HoldStatus.WAITING
    assert waiting.queue_position == 7
    assert waiting.frozen
    assert not available.frozen


def test_dates() -> None:
    assert parser.parse_date("Due date: 1.2.2027") == date(2027, 2, 1)
    assert parser.parse_date("31.2.2027") is None
    assert parser.parse_date(None) is None


def test_next_page() -> None:
    page = '<ul class="pagination"><li><a href="/MyResearch/CheckedOut?page=2&amp;lng=en-gb">2</a></li></ul>'
    assert parser.has_next_page(page, 1)
    assert not parser.has_next_page(page, 2)


def test_listed_loan_count() -> None:
    assert parser.listed_loan_count(fixture("loans.html")) == 3
    assert parser.listed_loan_count(fixture("loans_empty.html")) is None


def test_loan_details() -> None:
    first, second, _ = parser.parse_loans(fixture("loans.html"))

    assert first.author == "Jansson, Tove"
    assert first.format == "Book"
    assert first.year == "1946"
    assert first.barcode == "31234000123456"
    assert first.checkout_date == date(2026, 10, 1)
    assert first.borrowing_location == "Oodi"
    assert first.notices == ()
    assert first.renewed is None

    assert second.author is None
    assert second.notices == ("Item has holds", "Item Overdue")


def test_renewal_answer() -> None:
    page = fixture("loans_renewed.html")
    first, second, third = parser.parse_loans(page)

    assert first.renewed is True
    assert first.due_date == date(2026, 11, 12)
    assert first.notices == ()
    assert second.renewed is None
    assert third.renewed is False
    assert third.renew_message == "Item has holds"

    assert parser.page_messages(page) == [
        "1 item(s) renewed of total 3 checked out items.",
        "1 item(s) could not be renewed",
    ]


def test_renew_form() -> None:
    form = parser.renew_form(fixture("loans.html"), "https://helmet.finna.fi/MyResearch/CheckedOut")
    assert form == parser.RenewForm("https://helmet.finna.fi/MyResearch/CheckedOut", "abc")
    assert parser.renew_form(fixture("loans_empty.html"), "https://x") is None


def test_login_errors_that_mean_a_wrong_pin() -> None:
    # What the web library answers a wrong card number and PIN.
    assert parser.is_invalid_login("Invalid login -- please try again.")
    assert parser.is_invalid_login("Invalid Patron Login")
    assert not parser.is_invalid_login("We cannot log you in at this time. Please try again later.")
    assert not parser.is_invalid_login("The request could not be processed. Please try again.")
    assert not parser.is_invalid_login("Our Library Management System is currently under maintenance.")
    assert not parser.is_invalid_login(None)
    assert parser.is_invalid_login("Credentials do not match! Access denied.")
    assert not parser.is_invalid_login("Something went wrong. Please try again.")
    assert not parser.is_invalid_login("Invalid CSRF token")
    assert parser.is_account_locked("Your account is locked. Contact library customer service.")
    assert not parser.is_account_locked("Invalid login -- please try again.")


def test_page_error_falls_back_to_other_messages() -> None:
    page = '<div class="alert alert-info">Under maintenance</div><div class="alert alert-danger">Invalid login</div>'
    assert parser.page_error(page) == "Invalid login"
    assert parser.page_error('<div class="alert alert-info">Under maintenance</div>') == "Under maintenance"
    assert parser.page_error("<p>Nothing</p>") is None


def _available_hold_page(alert: str) -> str:
    return (
        '<table><tr class="myresearch-row result"><td><h3 class="record-title">Hiljainen helvetti</h3></td>'
        '<td><div class="holds-status-information">'
        '<div class="pickup-location-container"><strong>Pickup Location:</strong> Herttoniemi</div>'
        f'<div class="alert alert-success">{alert}</div></div></td></tr></table>'
    )


def test_hold_shelf_number_is_read_from_either_label() -> None:
    # The page is fetched in English, where the shelf is "Pickup number" on one page and "Hold shelf" on another.
    for alert in (
        "Available for Pickup Until 20.11.2026<br><strong>Pickup number:</strong> 67",
        "Available for Pickup Until 20.11.2026<br><strong>Hold shelf:</strong> 67",
        "Available for Pickup Until 20.11.2026 Hold shelf: 67",
    ):
        (hold,) = parser.parse_holds(_available_hold_page(alert))

        assert hold.pickup_by == date(2026, 11, 20), alert
        assert hold.pickup_number == "67", alert


def test_hold_shelf_number_is_read_without_a_last_pickup_day() -> None:
    # A hold the page gives no last pickup day for still shows its shelf.
    (hold,) = parser.parse_holds(_available_hold_page("Available for Pickup<br><strong>Pickup number:</strong> 67"))

    assert hold.status is HoldStatus.AVAILABLE
    assert hold.pickup_by is None
    assert hold.pickup_number == "67"


def test_hold_shelf_of_several_words_is_read_whole() -> None:
    (hold,) = parser.parse_holds(
        _available_hold_page("Available for Pickup Until 20.11.2026<br><strong>Hold shelf:</strong> A 12<br>Other text")
    )

    assert hold.pickup_number == "A 12"


def test_hold_without_shelf_number_has_none() -> None:
    (hold,) = parser.parse_holds(_available_hold_page("Available for Pickup Until 20.11.2026"))

    assert hold.status is HoldStatus.AVAILABLE
    assert hold.pickup_number is None


def test_loans_read_each_bold_label_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reading a row's bold labels is work per row: the parser must walk them once, not once per field."""
    page = fixture("loans.html")
    labels = len(BeautifulSoup(page, "html.parser").select("tr.myresearch-row strong"))
    assert labels > 0

    reads = count_strong_reads(monkeypatch)
    parser.parse_loans(page)

    assert reads() <= labels

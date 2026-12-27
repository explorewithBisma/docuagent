"""Company isolation (Task 23 step 3). Two companies, each with its own documents; company B must never read, change, confirm, download or export company A's
data, and nobody without a login gets anything. Plus the two guards that keep it true when the code grows: a scan of the source for queries that skip the
scope, and a walk over every route that fails for one nobody classified."""

import re
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from backend.api.agent import get_agent_llm
from backend.api.documents import get_extractor
from backend.llm.base import LLMRateLimitError
from backend.llm.runner import ResilientExtractor
from backend.main import app
from backend.models import ChatSession, Document, UsageEvent, utcnow
from backend.services import scope as scope_module
from backend.services.scope import Scope
from test_agent import ScriptedAgent, call, calls, say

ROOT = Path(__file__).resolve().parents[1]
GONE = 999_999                                                  # an id no document has


# --- two companies ------------------------------------------------------------------------------------------------------------------------------
def upload(browser, data, name="doc.pdf"):
    return browser.post("/documents/upload", files={"file": (name, data, "application/pdf")})


def make_document(browser, data) -> dict:
    response = upload(browser, data)
    assert response.status_code == 200, response.text
    return response.json()["document"]


@pytest.fixture
def alice(make_account):
    return make_account("alice@alpha.example", "Alpha Ltd")


@pytest.fixture
def bob(make_account):
    return make_account("bob@beta.example", "Beta Ltd")


@pytest.fixture
def a(login_as, alice):
    return login_as(alice)


@pytest.fixture
def b(login_as, bob):
    return login_as(bob)


@pytest.fixture
def world(a, b, sample_files):
    """Alpha: a SAVED invoice (Northwind) and a draft (Blue Harbor). Beta: a draft receipt (Corner Cafe). Each company's data has words the other's lacks."""
    saved = make_document(a, sample_files["1_clean_invoice"])
    assert a.post(f"/documents/{saved['id']}/confirm").status_code == 200
    draft = make_document(a, sample_files["3_math_error"])
    theirs = make_document(b, sample_files["2_receipt"])
    return {"a_saved": saved["id"], "a_draft": draft["id"], "b_draft": theirs["id"]}


ALPHA_ONLY = ["Blue Harbor Logistics", "INV-77", "Freight Hamburg - Rotterdam", "EUR", "Northwind", "TAX-100200", "INV-2024-001"]
BETA_ONLY = ["Corner Cafe", "R-5521", "Coffee", "Muffin"]


def every_cell(content: bytes) -> list[str]:
    workbook = load_workbook(BytesIO(content))
    return [str(cell) for sheet in workbook.worksheets for row in sheet.iter_rows(values_only=True) for cell in row if cell is not None]


def same_answer(first, second, ids=()):
    """Two error answers are the same when only the number the caller asked for differs."""
    def clean(response):
        text = response.text
        for number in ids:
            text = text.replace(str(number), "N")
        return response.status_code, text
    return clean(first) == clean(second)


# --- no login, no data ------------------------------------------------------------------------------------------------------------------------
PUBLIC = {("GET", "/health"), ("POST", "/auth/register"), ("POST", "/auth/login"), ("POST", "/auth/logout")}
LOGIN_ONLY = {("GET", "/auth/me")}
DOCUMENT_ID_ROUTES = {("GET", "/documents/{document_id}"), ("GET", "/documents/{document_id}/file"), ("PATCH", "/documents/{document_id}"),
                      ("POST", "/documents/{document_id}/confirm")}
DOCUMENT_ROUTES = {("POST", "/documents/upload"), ("GET", "/documents"), ("GET", "/documents/export.xlsx")}
AGENT_ROUTES = {("POST", "/agent/chat"), ("GET", "/agent/documents/{document_id}/session"), ("POST", "/agent/documents/{document_id}/approve"),
                ("POST", "/agent/documents/{document_id}/reject")}
CLASSIFIED = PUBLIC | LOGIN_ONLY | DOCUMENT_ID_ROUTES | DOCUMENT_ROUTES | AGENT_ROUTES
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def operations() -> set[tuple[str, str]]:
    return {(method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item if method in {"get", "post", "put", "patch", "delete"}}


def test_the_route_guard_every_route_is_public_or_needs_a_login_and_a_new_unclassified_route_fails_this_test():
    unclassified = sorted(operations() - CLASSIFIED)
    missing = sorted(CLASSIFIED - operations())
    assert not unclassified, f"New route(s) {unclassified}: decide whether they are public, then add them to the lists in tests/test_isolation.py and test them with two companies."
    assert not missing, f"These routes no longer exist, remove them from the lists: {missing}"


def concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


@pytest.mark.parametrize("method,path", sorted(CLASSIFIED - PUBLIC))
def test_without_a_login_every_route_that_is_not_public_answers_401(anonymous, method, path):
    response = anonymous.request(method, concrete(path), json={} if method in UNSAFE else None)
    assert response.status_code == 401, f"{method} {path} answered {response.status_code}"
    assert response.json() == {"detail": "You are not logged in."}


def test_a_cookie_that_belongs_to_nobody_is_not_a_login(anonymous, settings, world):
    anonymous.cookies.set(settings.session_cookie_name, "not-a-real-token")
    assert anonymous.get("/documents").status_code == 401


@pytest.mark.parametrize("method,path", sorted((DOCUMENT_ID_ROUTES | DOCUMENT_ROUTES | AGENT_ROUTES) & {(m, p) for m, p in CLASSIFIED if m in UNSAFE}))
def test_a_request_that_changes_something_needs_a_trusted_origin_even_when_logged_in(a, world, method, path):
    a.headers.pop("Origin")
    assert a.request(method, concrete(path).replace("/1", f"/{world['a_draft']}", 1) if "/documents/" in path else concrete(path), json={}).status_code == 403
    a.headers["Origin"] = "https://evil.example"
    assert a.request(method, concrete(path), json={}).status_code == 403
    assert a.get(f"/documents/{world['a_draft']}").status_code == 200                       # reading needs no Origin and the document is untouched
    assert a.get(f"/documents/{world['a_draft']}").json()["status"] == "draft"


# --- another company's document: the same 404 as a missing one ------------------------------------------------------------------------
def ask(browser, route, number):
    method, path = route
    url = path.replace("{document_id}", str(number))
    body = {"vendor_name": "Hacked Ltd"} if method == "PATCH" else {"override_issues": True, "acknowledge_instruction_warning": True} if method == "POST" else None
    return browser.request(method, url, json=body)


@pytest.mark.parametrize("route", sorted(DOCUMENT_ID_ROUTES))
@pytest.mark.parametrize("which", ["a_saved", "a_draft"])
def test_company_b_gets_404_for_company_as_document_exactly_like_for_one_that_does_not_exist(a, b, world, route, which):
    before = a.get(f"/documents/{world[which]}").json()
    theirs, missing = ask(b, route, world[which]), ask(b, route, GONE)
    assert theirs.status_code == 404, f"{route} answered {theirs.status_code} (403 would tell B the document exists)"
    assert same_answer(theirs, missing, ids=(world[which], GONE))
    assert a.get(f"/documents/{world[which]}").json() == before                              # nothing changed on A's side


@pytest.mark.parametrize("route", sorted(DOCUMENT_ID_ROUTES))
def test_the_same_requests_work_for_the_company_that_owns_the_document(a, world, route):
    assert ask(a, route, world["a_draft"]).status_code == 200                                # (so the 404s above are about ownership, not a broken route)


def test_company_b_cannot_confirm_company_as_draft_even_with_every_override(a, b, world):
    response = b.post(f"/documents/{world['a_draft']}/confirm", json={"override_issues": True, "acknowledge_instruction_warning": True})
    assert response.status_code == 404
    assert a.get(f"/documents/{world['a_draft']}").json()["status"] == "draft"


def test_the_list_shows_only_the_callers_own_documents(a, b, world):
    assert {d["id"] for d in a.get("/documents").json()} == {world["a_saved"], world["a_draft"]}
    assert {d["id"] for d in b.get("/documents").json()} == {world["b_draft"]}
    assert [d["id"] for d in b.get("/documents?status=confirmed").json()] == []


def test_no_response_names_the_company_or_shows_another_companys_data(a, b, world):
    for browser in (a, b):
        assert "company_id" not in browser.get("/documents").text
    assert all(word not in b.get("/documents").text for word in ALPHA_ONLY)
    assert all(word not in a.get("/documents").text for word in BETA_ONLY)


def test_a_patch_cannot_move_a_document_to_another_company(a, bob, world, session):
    assert a.patch(f"/documents/{world['a_draft']}", json={"company_id": bob.company_id}).status_code == 422
    session.expire_all()
    assert session.get(Document, world["a_draft"]).company_id != bob.company_id


def test_an_upload_cannot_choose_its_company(a, bob, sample_files, session):
    response = a.post("/documents/upload", files={"file": ("x.pdf", sample_files["4_missing_invoice_number"], "application/pdf")}, data={"company_id": str(bob.company_id)})
    assert response.status_code == 200
    session.expire_all()
    assert session.get(Document, response.json()["document"]["id"]).company_id != bob.company_id


# --- the export: scan EVERY cell -------------------------------------------------------------------------------------------------------------
def test_the_export_holds_only_the_callers_data_in_every_cell_of_every_sheet(a, b, world):
    alpha = every_cell(a.get("/documents/export.xlsx?status=all").content)
    beta = every_cell(b.get("/documents/export.xlsx?status=all").content)
    assert any("Blue Harbor Logistics" in cell for cell in alpha) and any("Corner Cafe" in cell for cell in beta)        # the scan is looking at real data
    assert not [cell for cell in beta if any(word in cell for word in ALPHA_ONLY)]
    assert not [cell for cell in alpha if any(word in cell for word in BETA_ONLY)]


def test_the_export_filters_never_widen_the_scope(a, b, world):
    for query in ("?status=confirmed", "?status=draft", "?status=all", "?status=all&date_from=2000-01-01&date_to=2099-12-31"):
        cells = every_cell(b.get(f"/documents/export.xlsx{query}").content)
        assert not [cell for cell in cells if any(word in cell for word in ALPHA_ONLY)], query


def test_a_company_with_no_documents_exports_an_empty_workbook(make_account, login_as, world):
    newcomer = login_as(make_account("carol@gamma.example", "Gamma Ltd"))
    cells = every_cell(newcomer.get("/documents/export.xlsx?status=all").content)
    assert not [cell for cell in cells if any(word in cell for word in ALPHA_ONLY + BETA_ONLY)]


# --- the same file, the same invoice, in two companies -----------------------------------------------------------------------------------------
def test_the_same_file_in_another_company_is_a_new_document_and_never_mentions_the_first(a, b, world, sample_files, fake_llm, settings):
    calls_before = fake_llm.calls
    response = upload(b, sample_files["1_clean_invoice"])                                    # A already holds exactly these bytes
    body = response.json()
    assert response.status_code == 200 and body["file_duplicate"] is False and body["document"]["id"] != world["a_saved"]
    assert f"#{world['a_saved']}" not in body["message"] and fake_llm.calls == calls_before + 1          # the AI read it for B
    assert body["document"]["duplicate"] is None                                              # A's saved copy is invisible to B's duplicate check


def test_the_same_file_twice_in_one_company_is_still_one_document_and_no_second_ai_call(a, world, sample_files, fake_llm):
    calls_before = fake_llm.calls
    body = upload(a, sample_files["1_clean_invoice"]).json()
    assert body["file_duplicate"] is True and body["document"]["id"] == world["a_saved"] and fake_llm.calls == calls_before


def test_the_duplicate_check_compares_only_within_the_company(a, b, world, sample_files):
    copy_in_b = make_document(b, sample_files["5_duplicate_invoice"])                          # same vendor and number as A's SAVED invoice
    assert copy_in_b["duplicate"] is None and b.post(f"/documents/{copy_in_b['id']}/confirm").status_code == 200   # B may save it
    copy_in_a = make_document(a, sample_files["5_duplicate_invoice"])
    assert copy_in_a["duplicate"]["kind"] == "exact" and copy_in_a["duplicate"]["document_id"] == world["a_saved"]
    assert a.post(f"/documents/{copy_in_a['id']}/confirm").status_code == 409                    # inside A it is still blocked for good
    assert f"#{copy_in_b['id']}" not in copy_in_a["duplicate"]["reason"] and f"#{world['a_saved']}" in copy_in_a["duplicate"]["reason"]


def test_a_duplicate_inside_company_b_points_at_company_bs_own_document(b, a, world, sample_files):
    first = make_document(b, sample_files["1_clean_invoice"])
    assert b.post(f"/documents/{first['id']}/confirm").status_code == 200
    again = make_document(b, sample_files["5_duplicate_invoice"])
    assert again["duplicate"]["document_id"] == first["id"] != world["a_saved"]
    assert a.get(f"/documents/{first['id']}").status_code == 404                              # and A cannot open the document the message names


# --- the services refuse a foreign document even when something hands it over ------------------------------------------------------------------
def test_a_service_given_another_companys_document_refuses_and_changes_nothing(world, session, settings, bob):
    from backend.services import documents as docs
    foreign = session.get(Document, world["a_draft"])
    before = (dict(foreign.data), list(foreign.issues), foreign.status)
    for call_it in (lambda: docs.apply_patch(session, settings, bob.scope, foreign, {"vendor_name": "Hacked Ltd"}),
                    lambda: docs.refresh(session, settings, bob.scope, foreign),
                    lambda: docs.confirm(session, settings, bob.scope, foreign, override_issues=True, acknowledged_instructions=True)):
        with pytest.raises(docs.WorkflowError) as refused:
            call_it()
        assert refused.value.status_code == 404
    session.expire_all()
    assert (dict(foreign.data), list(foreign.issues), foreign.status) == before


# --- stored files ---------------------------------------------------------------------------------------------------------------------------------
def test_each_company_has_its_own_folder_for_its_files(a, b, alice, bob, world, sample_files, settings):
    made = make_document(b, sample_files["1_clean_invoice"])                                  # the same bytes as A's file
    assert (settings.upload_dir / str(alice.company_id)).is_dir() and (settings.upload_dir / str(bob.company_id)).is_dir()
    assert len(list((settings.upload_dir / str(alice.company_id)).iterdir())) == 2 and len(list((settings.upload_dir / str(bob.company_id)).iterdir())) == 2
    assert a.get(f"/documents/{world['a_saved']}/file").content == b.get(f"/documents/{made['id']}/file").content == sample_files["1_clean_invoice"]


def test_the_file_route_serves_only_files_inside_the_upload_folder(a, world, session, settings, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("not an upload")
    for path in (secret, settings.upload_dir / ".." / "secret.txt", Path("C:/Windows/win.ini")):
        session.get(Document, world["a_draft"]).file_path = str(path)
        session.commit()
        response = a.get(f"/documents/{world['a_draft']}/file")
        assert response.status_code == 404 and "not an upload" not in response.text


def test_a_missing_file_is_a_404_not_a_server_error(a, world, session):
    session.get(Document, world["a_draft"]).file_path = "uploads/gone.pdf"
    session.commit()
    assert a.get(f"/documents/{world['a_draft']}/file").status_code == 404


def test_files_from_before_company_folders_are_still_served(a, world, session, settings, sample_files):
    legacy = settings.upload_dir / "legacy.pdf"                                                # the old flat layout: uploads/<hash>.pdf
    legacy.write_bytes(sample_files["3_math_error"])
    session.get(Document, world["a_draft"]).file_path = str(legacy)
    session.commit()
    assert a.get(f"/documents/{world['a_draft']}/file").content == sample_files["3_math_error"]


# --- the daily upload cap -----------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def clock(monkeypatch):
    now = {"t": utcnow()}
    monkeypatch.setattr(scope_module, "utcnow", lambda: now["t"])
    return now


def test_a_company_can_spend_only_its_daily_uploads_and_the_other_company_is_not_affected(a, b, sample_files, settings, clock):
    settings.daily_upload_cap = 2
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 200
    clock["t"] += timedelta(hours=1)
    assert upload(a, sample_files["2_receipt"]).status_code == 200
    clock["t"] += timedelta(hours=1)
    blocked = upload(a, sample_files["3_math_error"])
    assert blocked.status_code == 429 and "2 uploads" in blocked.json()["detail"]
    assert 22 * 3600 <= int(blocked.headers["Retry-After"]) <= 22 * 3600 + 1                   # the oldest upload (2 hours ago) frees a place in 22 hours
    assert upload(b, sample_files["3_math_error"]).status_code == 200                           # B has its own allowance
    assert a.get("/documents").json().__len__() == 2                                            # the blocked upload left no record


def test_the_cap_frees_up_again_after_24_hours(a, sample_files, settings, clock):
    settings.daily_upload_cap = 1
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 200
    assert upload(a, sample_files["2_receipt"]).status_code == 429
    clock["t"] += timedelta(hours=24, seconds=2)
    assert upload(a, sample_files["2_receipt"]).status_code == 200


def test_a_file_the_company_already_has_costs_nothing_and_works_even_at_the_cap(a, sample_files, settings, fake_llm):
    settings.daily_upload_cap = 1
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 200
    again = upload(a, sample_files["1_clean_invoice"])
    assert again.status_code == 200 and again.json()["file_duplicate"] is True and fake_llm.calls == 1


def test_a_call_that_fails_still_counts_so_a_broken_document_cannot_burn_the_quota(a, alice, sample_files, settings, session, fake_llm):
    class Busy(type(fake_llm)):
        def extract(self, source):
            raise LLMRateLimitError("quota exceeded")

    app.dependency_overrides[get_extractor] = lambda: ResilientExtractor([Busy({})], sleep=lambda seconds: None)
    settings.daily_upload_cap = 1
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 503
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 429
    assert scope_module.count_recent(session, alice.scope, "upload") == 1


def test_a_cap_of_zero_allows_no_ai_uploads(a, sample_files, settings):
    settings.daily_upload_cap = 0
    assert upload(a, sample_files["1_clean_invoice"]).status_code == 429


def test_an_invalid_file_costs_nothing(a, alice, settings, session):
    settings.daily_upload_cap = 1
    assert a.post("/documents/upload", files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).status_code == 415
    assert a.post("/documents/upload", files={"file": ("x.pdf", b"", "application/pdf")}).status_code == 400
    assert scope_module.count_recent(session, alice.scope, "upload") == 0


def test_the_usage_row_records_the_company_and_the_user(a, alice, sample_files, session):
    upload(a, sample_files["1_clean_invoice"])
    event = session.scalars(select(UsageEvent)).one()
    assert (event.company_id, event.user_id, event.kind) == (alice.company_id, alice.user_id, "upload")


# --- the agent: one chat per user and document, and only the caller's documents -------------------------------------------------------------------
@pytest.fixture
def agent(a, b):
    scripted = ScriptedAgent()
    app.dependency_overrides[get_agent_llm] = lambda: scripted
    return scripted


def chat(browser, message, document_id):
    return browser.post("/agent/chat", json={"message": message, "document_id": document_id})


def chat_about(browser, document_id):
    return browser.get(f"/agent/documents/{document_id}/session")


def request_save(browser, agent, document_id, save_anyway=True):
    agent.script = [calls(call("request_confirmation", {"document_id": document_id, "save_anyway": save_anyway})), say("Please approve.")]
    body = chat(browser, "Please save it anyway", document_id).json()
    assert body["pending_action"]["document_id"] == document_id
    return body


def chats_in_database(session) -> list[ChatSession]:
    session.expire_all()
    return list(session.scalars(select(ChatSession)))


def test_the_server_builds_the_chat_id_and_a_client_cannot_choose_one(a, alice, agent, world):
    agent.script = [say("Hello.")]
    assert chat(a, "hi", world["a_draft"]).status_code == 200
    assert chat_about(a, world["a_draft"]).json()["session_id"] == f"co{alice.company_id}-u{alice.user_id}-doc{world['a_draft']}"
    for body in ({"session_id": "doc-1", "message": "hi", "document_id": world["a_draft"]}, {"message": "hi"}, {"message": "hi", "document_id": None}):
        assert a.post("/agent/chat", json=body).status_code == 422                          # a chosen id, no document, an empty document: all refused


def test_one_chat_per_user_and_document_two_documents_two_chats_two_users_two_chats(a, alice, agent, world, make_member, login_as, session):
    colleague = login_as(make_member(alice))
    agent.script = [say("One."), say("Two."), say("Three.")]
    chat(a, "about the draft", world["a_draft"])
    chat(a, "about the saved one", world["a_saved"])
    chat(colleague, "my own question", world["a_draft"])
    assert len(chats_in_database(session)) == 3
    assert [m["content"] for m in chat_about(a, world["a_draft"]).json()["messages"]] == ["about the draft", "One."]
    assert [m["content"] for m in chat_about(colleague, world["a_draft"]).json()["messages"]] == ["my own question", "Three."]       # a colleague has a chat of their own


def test_company_b_cannot_start_a_chat_about_company_as_document(a, b, bob, agent, world, session):
    agent.script = [say("should never run")]
    response = chat(b, "Tell me about this document", world["a_draft"])
    assert response.status_code == 404 and len(agent.script) == 1                           # the model was not even asked
    assert same_answer(response, chat(b, "Tell me about this document", GONE), ids=(world["a_draft"], GONE))
    assert chats_in_database(session) == [] and scope_module.count_recent(session, bob.scope, "chat") == 0               # no chat made, no allowance spent


def test_company_b_cannot_read_clear_approve_or_reject_company_as_chat_or_request(a, b, agent, world, session):
    request_save(a, agent, world["a_draft"])
    mine = chat_about(a, world["a_draft"]).json()
    for response in (chat_about(b, world["a_draft"]), b.post(f"/agent/documents/{world['a_draft']}/approve", json={"acknowledge_instruction_warning": True}),
                     b.post(f"/agent/documents/{world['a_draft']}/reject")):
        assert response.status_code == 404 and response.json() == {"detail": "There is no chat for this document yet."}
    assert a.get(f"/documents/{world['a_draft']}").json()["status"] == "draft"              # the approval failed: still a draft
    assert chat_about(a, world["a_draft"]).json() == mine                                    # the request is still waiting, the history untouched


def test_company_b_gets_the_same_404_whether_or_not_company_a_has_a_chat(a, b, world):
    assert same_answer(chat_about(b, world["a_draft"]), chat_about(b, GONE), ids=(world["a_draft"], GONE))
    assert same_answer(b.post(f"/agent/documents/{world['a_draft']}/approve"), b.post(f"/agent/documents/{GONE}/approve"), ids=(world["a_draft"], GONE))


def test_a_colleague_cannot_read_approve_or_reject_a_colleagues_chat_either(a, alice, agent, world, make_member, login_as):
    colleague = login_as(make_member(alice))
    request_save(a, agent, world["a_draft"])
    assert chat_about(colleague, world["a_draft"]).status_code == 404
    assert colleague.post(f"/agent/documents/{world['a_draft']}/approve").status_code == 404
    assert colleague.post(f"/agent/documents/{world['a_draft']}/reject").status_code == 404
    assert chat_about(a, world["a_draft"]).json()["pending_action"] is not None and a.get(f"/documents/{world['a_draft']}").json()["status"] == "draft"


def test_saving_a_document_closes_the_waiting_request_in_every_colleagues_chat_of_that_company(a, alice, agent, world, make_member, login_as):
    colleague = login_as(make_member(alice))
    request_save(a, agent, world["a_draft"])
    request_save(colleague, agent, world["a_draft"])
    assert a.post(f"/documents/{world['a_draft']}/confirm", json={"override_issues": True}).status_code == 200      # saved on the review page
    for browser in (a, colleague):
        session_out = chat_about(browser, world["a_draft"]).json()
        assert session_out["pending_action"] is None and "closed because the document was confirmed" in session_out["messages"][-1]["content"]


def test_closing_save_requests_never_touches_another_companys_chats(a, bob, agent, world, session, settings):
    from backend.services import documents as docs
    request_save(a, agent, world["a_draft"])
    docs._close_save_requests(session, bob.scope, world["a_draft"])                         # company B "closes" a request for A's document id
    session.commit()                                                                        # (what confirm() does next: a change is only lost if nothing made it)
    session.expire_all()
    assert chat_about(a, world["a_draft"]).json()["pending_action"] is not None             # A's request is still waiting
    assert all(m["role"] != "note" for m in chat_about(a, world["a_draft"]).json()["messages"])


def test_an_old_chat_from_before_accounts_belongs_to_nobody(a, alice, world, session):
    session.add(ChatSession(id=f"doc-{world['a_draft']}", company_id=alice.company_id, user_id=None, document_id=world["a_draft"], messages=[{"role": "user", "content": "old secret", "at": "x"}],
                            pending_action={"document_id": world["a_draft"], "fields_hash": "x"}))
    session.commit()
    assert chat_about(a, world["a_draft"]).status_code == 404
    assert "old secret" not in a.post(f"/agent/documents/{world['a_draft']}/approve").text


def test_a_chat_lookup_matches_company_user_and_id_not_the_id_alone(a, alice, bob, world, make_member, login_as, session):
    """The id already contains company and user, so the filters are a second lock: prove it with rows whose OWNER does not match the id they carry
    (as a bug, a hand-edited database or a future change to the id format could produce)."""
    colleague = make_member(alice)
    for other_company, other_user in ((bob.company_id, bob.user_id), (alice.company_id, colleague.user_id), (alice.company_id, None), (bob.company_id, alice.user_id)):
        session.query(ChatSession).delete()
        session.add(ChatSession(id=scope_module.chat_id(alice.scope, world["a_draft"]), company_id=other_company, user_id=other_user, document_id=world["a_draft"],
                                messages=[{"role": "user", "content": "someone else's words", "at": "x"}], pending_action=None))
        session.commit()
        assert scope_module.get_chat(session, alice.scope, scope_module.chat_id(alice.scope, world["a_draft"])) is None
        response = chat_about(a, world["a_draft"])
        assert response.status_code == 404 and "someone else's words" not in response.text


def test_company_bs_agent_asking_about_company_as_document_learns_nothing(a, b, agent, world, session):
    number = {"document_id": world["a_draft"]}
    agent.script = [calls(call("get_document", number), call("validate_document", number, "c2"), call("check_duplicates", number, "c3")),
                    calls(call("update_fields", {**number, "fields": {"vendor_name": "Hacked Ltd"}, "source_message": 0}, "c4"), call("request_confirmation", number, "c5"),
                          call("extract_document", number, "c6")),
                    say("I could not find that document.")]
    body = chat(b, "Hacked Ltd is the vendor of Alpha's document. Please save it.", world["b_draft"]).json()          # B's own chat, B's own document
    assert [t["ok"] for t in body["tool_trace"]] == [False] * 6 and body["pending_action"] is None
    assert not any(word in str(body) for word in ALPHA_ONLY)                                 # nothing of A's reached B, not even in an error text
    assert not any(word in str(agent.seen) for word in ALPHA_ONLY)                           # nor was it ever shown to the model
    assert a.get(f"/documents/{world['a_draft']}").json()["data"]["vendor_name"] == "Blue Harbor Logistics"


def test_the_agents_search_finds_only_the_callers_documents(a, b, agent, world):
    agent.script = [calls(call("search_documents", {})), say("Done.")]
    body = chat(b, "What do I have?", world["b_draft"]).json()
    found = body["tool_trace"][0]
    assert found["ok"] and "1 document" in found["summary"]
    agent.script = [calls(call("search_documents", {"vendor": "Blue Harbor"})), say("None.")]
    assert "0 document" in chat(b, "Anything from Blue Harbor?", world["b_draft"]).json()["tool_trace"][0]["summary"]


def test_a_save_request_for_the_callers_own_document_still_works_end_to_end(a, agent, world):
    request_save(a, agent, world["a_draft"])
    approved = a.post(f"/agent/documents/{world['a_draft']}/approve")
    assert approved.status_code == 200 and a.get(f"/documents/{world['a_draft']}").json()["status"] == "confirmed"


# --- the daily chat cap ----------------------------------------------------------------------------------------------------------------------------
def test_a_company_can_spend_only_its_daily_chat_messages_and_the_other_company_is_not_affected(a, b, agent, world, settings, clock):
    settings.daily_chat_cap = 2
    agent.script = [say("1."), say("2."), say("other company.")]
    assert chat(a, "one", world["a_draft"]).status_code == 200
    clock["t"] += timedelta(hours=1)
    assert chat(a, "two", world["a_saved"]).status_code == 200                               # (another document of the same company: the same allowance)
    clock["t"] += timedelta(hours=1)
    blocked = chat(a, "three", world["a_draft"])
    assert blocked.status_code == 429 and "2 chats" in blocked.json()["detail"] and 22 * 3600 <= int(blocked.headers["Retry-After"]) <= 22 * 3600 + 1
    assert chat(b, "hello", world["b_draft"]).status_code == 200                              # B has its own allowance
    assert [m["content"] for m in chat_about(a, world["a_draft"]).json()["messages"]] == ["one", "1."]          # the blocked message was not stored
    clock["t"] += timedelta(hours=23)
    agent.script = [say("again.")]
    assert chat(a, "later", world["a_draft"]).status_code == 200


def test_a_chat_message_whose_model_call_fails_still_counts(a, alice, agent, world, settings, session):
    from backend.llm.base import LLMRateLimitError
    settings.daily_chat_cap = 1
    agent.script = [LLMRateLimitError("busy")]
    assert chat(a, "one", world["a_draft"]).status_code == 503
    assert chat(a, "two", world["a_draft"]).status_code == 429
    assert scope_module.count_recent(session, alice.scope, "chat") == 1


def test_approve_and_reject_cost_no_allowance_and_the_two_allowances_are_separate(a, alice, agent, world, settings, session):
    settings.daily_chat_cap = 1
    settings.daily_upload_cap = 1
    request_save(a, agent, world["a_draft"], save_anyway=True)                              # uses the one chat message
    assert a.post(f"/agent/documents/{world['a_draft']}/approve").status_code == 200       # still works at the cap
    assert chat(a, "more", world["a_saved"]).status_code == 429
    assert scope_module.count_recent(session, alice.scope, "upload") == 2                    # (the world's two Alpha uploads: a different kind, a different allowance)


# --- the source guard: only services/scope.py may start a document or chat query ------------------------------------------------------------------
DOCUMENT_QUERY = re.compile(r"select\(\s*Document\b|select_from\(\s*Document\b|\.get\(\s*Document\b|\.query\(\s*Document\b|update\(\s*Document\b|delete\(\s*Document\b"
                            r"|\bjoin\(\s*Document\b|Document\.__table__|(?i:\b(from|join|update|into)\s+documents\b)")
CHAT_QUERY = re.compile(r"select\(\s*ChatSession\b|select_from\(\s*ChatSession\b|\.get\(\s*ChatSession\b|\.query\(\s*ChatSession\b|update\(\s*ChatSession\b|delete\(\s*ChatSession\b"
                        r"|\bjoin\(\s*ChatSession\b|ChatSession\.__table__|(?i:\b(from|join|update|into)\s+chat_sessions\b)")
CHATS_NOT_SCOPED_YET: set[str] = set()                                                      # step 4 emptied it: no file may query chats by itself any more
SCOPE_MODULE = "backend/services/scope.py"


def python_files():
    for path in sorted((ROOT / "backend").rglob("*.py")):
        relative = path.relative_to(ROOT).as_posix()
        if "/migrations/" not in relative and "__pycache__" not in relative:
            yield relative, path.read_text(encoding="utf-8")


def code_only(text: str) -> str:
    """Without comments and docstring-like lines, so a sentence about `select(Document)` is not a query."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("#", '"""')))


def test_the_guard_patterns_catch_every_way_of_starting_a_document_or_chat_query():
    for bad in ("select(Document)", "select( Document ).where", "session.get(Document, 1)", "db.get( Document, x)", "session.query(Document)", "select(Document.id)",
                "select(func.count()).select_from(Document)", "update(Document)", "delete(Document)", "q.join(Document, a)", "Document.__table__", "SELECT * FROM documents",
                "text('delete from documents')"):
        assert DOCUMENT_QUERY.search(bad), bad
    for fine in ("scoped.documents(scope)", "doc: Document", "Document(company_id=1)", "isinstance(x, Document)", "DocumentOut(", "select(UsageEvent.at)"):
        assert not DOCUMENT_QUERY.search(fine), fine
    for bad in ("select(ChatSession)", "select( ChatSession ).where", "db.get(ChatSession, id)", "session.query(ChatSession)", "select(ChatSession.id)", "update(ChatSession)",
                "delete(ChatSession)", "q.join(ChatSession, a)", "ChatSession.__table__", "SELECT * FROM chat_sessions", "text('delete from chat_sessions')"):
        assert CHAT_QUERY.search(bad), bad
    for fine in ("chat: ChatSession", "ChatSession(id=x)", "scoped.chats(scope)", "scoped.get_chat(db, scope, id)", "list[ChatSession]"):
        assert not CHAT_QUERY.search(fine), fine


def test_only_the_scope_module_starts_document_or_chat_queries():
    offenders = [f"{name}: {m.group(0)}" for name, text in python_files() if name != SCOPE_MODULE
                 for pattern in (DOCUMENT_QUERY, CHAT_QUERY) for m in pattern.finditer(code_only(text))]
    assert not offenders, "Start document and chat queries with backend.services.scope (documents / get_document / find_by_hash / chats / get_chat): " + "; ".join(offenders)


def test_the_list_of_files_that_still_query_chats_by_themselves_is_empty():
    assert CHATS_NOT_SCOPED_YET == set()


def test_the_scope_module_is_where_document_and_chat_queries_live():
    text = code_only(dict(python_files())[SCOPE_MODULE])
    assert DOCUMENT_QUERY.search(text) and CHAT_QUERY.search(text)                          # if this fails the guard above guards nothing


def test_a_scope_is_two_plain_numbers_from_the_login(alice):
    assert alice.scope == Scope(alice.company_id, alice.user_id) and alice.company_id != 0

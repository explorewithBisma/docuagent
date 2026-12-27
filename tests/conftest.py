"""Shared test setup: a temporary database and upload folder, the 5 sample PDFs, and a FAKE LLM (no API calls anywhere)."""

import secrets
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import make_samples  # noqa: E402
from backend.api.documents import get_extractor  # noqa: E402
from backend.config import Settings, get_settings  # noqa: E402
from backend.database import Base, get_db, make_engine  # noqa: E402
from backend.llm.base import LLMClient  # noqa: E402
from backend.llm.runner import ResilientExtractor  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import AuthSession, Company, Membership, User, utcnow  # noqa: E402
from backend.schemas import Invoice  # noqa: E402
from backend.services.accounts import hash_token  # noqa: E402
from backend.services.scope import Scope  # noqa: E402


class FakeLLM(LLMClient):
    """Returns the Invoice a perfect extraction of each sample file would return, and counts the calls."""
    name = "fake"

    def __init__(self, answers: dict[bytes, Invoice]):
        self.answers, self.calls = answers, 0

    def is_configured(self) -> bool:
        return True

    def extract(self, source):
        self.calls += 1
        return self.answers[source.data].model_copy(deep=True)


@pytest.fixture(scope="session")
def sample_files(tmp_path_factory) -> dict[str, bytes]:
    return make_samples.build_all(tmp_path_factory.mktemp("samples"))


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}", upload_dir=tmp_path / "uploads", gemini_api_key="", groq_api_key="")


@pytest.fixture
def session(settings):
    engine = make_engine(settings.sqlalchemy_url)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as db:
        yield db


@pytest.fixture
def fake_llm(sample_files) -> FakeLLM:
    return FakeLLM({sample_files[name]: invoice for name, invoice in make_samples.SAMPLES.items()})


@pytest.fixture
def extractor(fake_llm) -> ResilientExtractor:
    return ResilientExtractor(clients=[fake_llm], sleep=lambda seconds: None)


ORIGIN = "http://localhost:5173"                     # an Origin the app trusts (CORS_ORIGINS default); every unsafe request must carry one


@dataclass
class Account:
    """A company with one logged-in user, made straight in the database (no password hashing, so tests stay fast)."""
    user_id: int
    company_id: int
    email: str
    token: str                                       # the value of the session cookie

    @property
    def scope(self) -> Scope:
        return Scope(company_id=self.company_id, user_id=self.user_id)


@pytest.fixture
def make_account(session):
    """`make_account(email, company)` -> Account. Call it twice for two companies."""
    def make(email: str = "alice@example.com", company: str = "Acme Ltd") -> Account:
        company_row, user = Company(name=company), User(email=email, password_hash="not-a-real-hash")
        session.add_all([company_row, user])
        session.flush()
        session.add(Membership(user_id=user.id, company_id=company_row.id, role="owner"))
        token, now = secrets.token_urlsafe(32), utcnow()
        session.add(AuthSession(token_hash=hash_token(token), user_id=user.id, company_id=company_row.id, created_at=now, expires_at=now + timedelta(days=14)))
        session.commit()
        return Account(user.id, company_row.id, email, token)
    return make


@pytest.fixture
def make_member(session):
    """`make_member(account, email)` -> a SECOND user of the same company (a colleague): same company_id, own user and own login."""
    def make(colleague_of: Account, email: str = "colleague@example.com") -> Account:
        user = User(email=email, password_hash="not-a-real-hash")
        session.add(user)
        session.flush()
        session.add(Membership(user_id=user.id, company_id=colleague_of.company_id, role="member"))
        token, now = secrets.token_urlsafe(32), utcnow()
        session.add(AuthSession(token_hash=hash_token(token), user_id=user.id, company_id=colleague_of.company_id, created_at=now, expires_at=now + timedelta(days=14)))
        session.commit()
        return Account(user.id, colleague_of.company_id, email, token)
    return make


@pytest.fixture
def account(make_account) -> Account:
    return make_account()


@pytest.fixture
def scope(account) -> Scope:
    return account.scope


@pytest.fixture
def api(settings, session, extractor):
    """The real FastAPI app with the database, settings and LLM swapped for the test ones."""
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_extractor] = lambda: extractor
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
def anonymous(api) -> TestClient:
    """A browser that is not logged in (it still sends a trusted Origin, so only the missing login can refuse it)."""
    return TestClient(api, headers={"Origin": ORIGIN})


@pytest.fixture
def login_as(api, settings):
    """`login_as(account)` -> a TestClient holding that account's session cookie. Each call is its own browser (own cookie jar)."""
    def make(who: Account) -> TestClient:
        browser = TestClient(api, headers={"Origin": ORIGIN})
        browser.cookies.set(settings.session_cookie_name, who.token)
        return browser
    return make


@pytest.fixture
def client(login_as, account) -> TestClient:
    """The default test browser: logged in as `account` (company "Acme Ltd")."""
    return login_as(account)

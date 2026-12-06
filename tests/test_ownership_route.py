from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_tracer_page_is_served_inside_the_app():
    r = client.get("/ownership/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]


def test_tracer_api_traces_a_sample_company():
    companies = client.get("/ownership/api/companies").json()
    assert companies
    r = client.get(f"/ownership/api/trace/{companies[0]['id']}")
    assert r.status_code == 200 and "verdict" in r.json()


def test_dashboards_link_to_the_tracer():
    assert 'href="/ownership/"' in client.get("/redesign").text
    assert 'href="/ownership/"' in client.get("/").text


def test_every_page_links_home():
    assert 'href="/"' in client.get("/redesign").text
    assert 'back.href = inApp ? "/"' in client.get("/ownership/").text

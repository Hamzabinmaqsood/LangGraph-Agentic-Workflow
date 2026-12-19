import asyncio
import re
import secrets
import xml.etree.ElementTree as ET
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pydantic import SecretStr

from app.main import create_app
from app.rag_service import MAX_BYTES, chunk_text


def client(settings, store):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings, store), raise_app_exceptions=False),
        base_url="http://local",
    )


def test_chunk_boundaries():
    assert chunk_text("   ") == []
    assert chunk_text("ab cd ef", 5, 2) == ["ab cd", "cd ef"]
    with pytest.raises(ValueError):
        chunk_text("text", 5, 5)


async def test_workspace_and_assets_available_before_unlock(settings):
    settings.api_token = SecretStr(secrets.token_hex(16))
    async with client(settings, Mock()) as http:
        page = await http.get("/")
        assert page.status_code == 200
        assert 'data-theme="dark"' in page.text
        assert "default-src 'self'" in page.headers["Content-Security-Policy"]
        info = (await http.get("/openapi.json")).json()["info"]
        assert info["title"].startswith("CiteTrail") and "CiteTrail" in page.text
        assert info["contact"]["name"] == "Hamza Bin Maqsood"
        assert info["contact"]["name"] in page.text and info["contact"]["url"] in page.text
        assets = set(re.findall(r'(?:src|href)="(/static/[^"#]+)', page.text))
        css = (await http.get("/static/style.css")).text
        assets.update(re.findall(r'url\("(/static/[^"]+)"\)', css))
        assert {"/static/theme.js", "/static/app.js", "/static/icons.svg"} <= assets
        for path in assets:
            resource = await http.get(path)
            assert resource.status_code == 200 and resource.content, path
            if path.endswith(".svg"):
                root = ET.fromstring(resource.content)
                if path.endswith("icons.svg"):
                    used = set(re.findall(r'icons\.svg#([^"]+)', page.text))
                    assert used <= {symbol.get("id") for symbol in root}


@pytest.mark.parametrize(
    "body",
    [
        {"question": " "},
        {"question": "q", "top_k": 11},
        {"question": "q", "document_ids": []},
        {"question": "x", "junk": "sensitive"},
    ],
)
async def test_safe_validation(settings, body):
    async with client(settings, Mock()) as http:
        response = await http.post("/chat", json=body)
        assert response.status_code == 422 and "sensitive" not in response.text


async def test_guard_runs_before_parsing(settings):
    settings.api_token = SecretStr(secrets.token_hex(16))
    async with client(settings, Mock()) as http:
        assert (await http.post("/chat", content=b"{")).status_code == 401
        assert (await http.get("/documents")).status_code == 401
        assert (await http.delete("/documents/1")).status_code == 401
        assert (await http.post("/ingest")).status_code == 401
        http.headers["Authorization"] = "Bearer " + settings.api_token.get_secret_value()
        assert (await http.post("/chat", json={})).status_code == 422
        assert (await http.post("/ingest", content=b"x" * (MAX_BYTES + 65537))).status_code == 413


async def test_timeout_and_safe_exception(settings):
    settings.chat_timeout_seconds = 0.05
    store = Mock(search=AsyncMock(side_effect=RuntimeError("private upstream details")))
    async with client(settings, store) as http:
        response = await http.post("/chat", json={"question": "test"})
        assert response.status_code == 500 and "private" not in response.text
        store.search.side_effect = None

        async def slow(*args):
            await asyncio.sleep(2)

        store.search.side_effect = slow
        assert (await http.post("/chat", json={"question": "test"})).status_code == 504


async def test_ingest_filter_delete_and_cascade(settings, store):
    async with client(settings, store) as http:
        assert (await http.get("/health")).status_code == 200
        for name, data, code in [
            ("wrong.exe", b"hello", 415),
            ("empty.txt", b"", 400),
            ("fake.pdf", b"invalid", 422),
            ("bad.txt", b"\x00", 422),
        ]:
            response = await http.post("/ingest", files={"file": (name, data)})
            assert response.status_code == code, response.text
        doc_ids = []
        for city in ["Dublin", "London"]:
            res = await http.post(
                "/ingest", files={"file": ("same.md", f"The backup region is {city}.")}
            )
            assert res.status_code == 201
            doc_ids.append(res.json()["id"])
        page = await http.get("/documents", params={"before_id": doc_ids[1]})
        assert [d["id"] for d in page.json()] == doc_ids[:1]
        result = await http.post(
            "/chat", json={"question": "What is the backup region?", "document_ids": doc_ids[:1]}
        )
        assert result.status_code == 200
        assert "Dublin" in result.json()["answer"] and "London" not in result.text
        assert (await http.delete(f"/documents/{doc_ids[0]}")).status_code == 200
        assert (await http.delete(f"/documents/{doc_ids[0]}")).status_code == 404
        result = await http.post(
            "/chat", json={"question": "What is the backup region?", "document_ids": doc_ids[:1]}
        )
        assert result.json()["retrieved"] == [] and result.json()["groundedness"] == "abstained"

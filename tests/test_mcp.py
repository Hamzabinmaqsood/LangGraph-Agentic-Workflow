from mcp.shared.memory import create_connected_server_and_client_session

from mcp_server import create_server


async def test_mcp_tools_over_protocol(store):
    indexed = await store.ingest("employee.md", b"Annual leave is 20 days.")
    server = create_server(store)
    async with create_connected_server_and_client_session(server) as session:
        tools = (await session.list_tools()).tools
        assert {t.name for t in tools} == {
            "search_knowledge_base",
            "list_documents",
            "get_document_chunks",
        }
        assert all(t.annotations.readOnlyHint for t in tools)
        docs = await session.call_tool("list_documents", {})
        assert not docs.isError and docs.structuredContent["result"][0]["id"] == indexed.id
        chunks = await session.call_tool("get_document_chunks", {"document_id": indexed.id})
        assert chunks.structuredContent["result"][0]["content"] == "Annual leave is 20 days."
        search = await session.call_tool(
            "search_knowledge_base",
            {"query": "annual leave", "top_k": 1, "document_ids": [indexed.id]},
        )
        assert not search.isError and search.structuredContent["result"][0]["chunk_index"] == 0
        invalid = await session.call_tool("search_knowledge_base", {"query": "q", "top_k": 11})
        assert invalid.isError
        missing = await session.call_tool("get_document_chunks", {"document_id": indexed.id + 10})
        assert missing.isError and "Document not found" in missing.content[0].text

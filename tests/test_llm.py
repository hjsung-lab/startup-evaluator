from server import llm


def test_mock_returns_fixture(monkeypatch):
    monkeypatch.setenv("MOCK_LLM", "1")
    result = llm.call_llm(system="s", messages=[{"role": "user", "content": "hi"}])
    assert result == llm.load_fixture()
    assert result["mock"] is True

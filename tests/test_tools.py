from app.tools import ToolContext, ToolRegistry, default_registry
from app.tools.registry import ToolError


async def test_schema_hides_context_and_reads_docstring():
    reg = ToolRegistry()

    @reg.tool()
    def greet(ctx: ToolContext, name: str, times: int = 1) -> str:
        """Say hi.

        Args:
            name: who to greet
            times: repeat count
        """
        return "hi " * times + name

    fn = reg.schemas()[0]["function"]
    assert fn["name"] == "greet"
    assert fn["description"] == "Say hi."
    props = fn["parameters"]["properties"]
    assert set(props) == {"name", "times"}
    assert props["name"]["description"] == "who to greet"
    assert fn["parameters"]["required"] == ["name"]


async def test_call_validates_and_reports_errors(ctx):
    reg = ToolRegistry()

    @reg.tool()
    def add(a: int, b: int) -> int:
        return a + b

    @reg.tool()
    def boom() -> None:
        raise ToolError("nope")

    assert (await reg.call("add", '{"a": 1, "b": 2}', ctx)).content == 3
    bad = await reg.call("add", '{"a": "x"}', ctx)
    assert not bad.ok and "invalid arguments" in bad.error
    assert not (await reg.call("add", "{not json", ctx)).ok
    assert "unknown tool" in (await reg.call("nope", "{}", ctx)).error
    assert (await reg.call("boom", "{}", ctx)).error == "nope"
    extra = await reg.call("add", '{"a": 1, "b": 2, "c": 3}', ctx)
    assert not extra.ok  # extra="forbid": hallucinated args are rejected


async def test_timeout(ctx):
    import asyncio

    reg = ToolRegistry()

    @reg.tool()
    async def slow() -> None:
        await asyncio.sleep(1)

    r = await reg.call("slow", "{}", ctx, timeout_s=0.05)
    assert not r.ok and "timed out" in r.error


async def test_builtin_contract_matches_requirements():
    names = set(default_registry().tools)
    contract = {"get_resume", "get_job", "search_knowledge", "add_application", "update_application",
                "list_applications", "calc_compensation", "create_reminder"}
    assert contract <= names
    assert default_registry().get("create_reminder").requires_confirmation


async def test_builtin_tools(ctx):
    reg = default_registry()
    assert "林一舟" in (await reg.call("get_resume", {"resume_id": "r001"}, ctx)).content["content"]
    assert not (await reg.call("get_job", {"job_id": "jd999"}, ctx)).ok

    hits = (await reg.call("search_knowledge", {"query": "Redis RDB AOF 持久化"}, ctx)).content["results"]
    assert hits[0]["doc_id"] == "k003"

    await reg.call("add_application", {"company": "星河智能科技", "position": "AI Agent", "status": "applied"}, ctx)
    await reg.call("update_application", {"company": "星河智能", "status": "interviewing"}, ctx)
    apps = (await reg.call("list_applications", {"status": "interviewing"}, ctx)).content["applications"]
    assert [a["company"] for a in apps] == ["星河智能科技"]

    comp = (await reg.call("calc_compensation", {"monthly_base": 28000, "months": 13, "stock_per_year": 40000,
                                                 "signing_bonus": 30000}, ctx)).content
    assert comp["first_year_total"] == 434000 and comp["recurring_annual_total"] == 404000


async def test_output_tool_records_structured_result(ctx):
    reg = default_registry()
    r = await reg.call("present_job_profile", {"profile": {"title": "后端", "city": "杭州", "min_years": 0}}, ctx)
    assert r.ok and ctx.outputs[0]["type"] == "job_profile" and ctx.outputs[0]["data"]["city"] == "杭州"

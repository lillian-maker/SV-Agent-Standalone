import ast
from pathlib import Path


def test_worker_httpx_clients_disable_trust_env_and_set_timeout() -> None:
    tasks_path = Path(__file__).parents[2] / "app" / "worker" / "tasks.py"
    tree = ast.parse(tasks_path.read_text(encoding="utf-8"))
    found = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "AsyncClient"
            and isinstance(func.value, ast.Name)
            and func.value.id == "httpx"
        ):
            found += 1
            keywords = {kw.arg: kw.value for kw in node.keywords}
            assert "trust_env" in keywords, f"line {node.lineno} missing trust_env=False"
            assert isinstance(keywords["trust_env"], ast.Constant)
            assert keywords["trust_env"].value is False, f"line {node.lineno} trust_env not False"
            assert "timeout" in keywords, f"line {node.lineno} missing explicit timeout"
    assert found == 4

"""校验纯业务依赖、命令入口和表现层的架构边界。"""

import ast
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "astrbot_plugin_checkin_calendar"
DOMAIN = {
    "database", "risk", "store", "gacha.catalog", "gacha.collection", "gacha.engine",
    "gacha.queries", "gacha.repository", "gacha.rewards", "gacha.schema", "gacha.service", "gacha.state",
}
PRESENTATION = {
    "gacha.presentation", "gacha.views", "history", "presentation", "ranking", "rendering", "roulette",
}


def runtime_modules():
    paths = [
        *ROOT.glob("*.py"),
        *(path for package in ("gacha", "adapters", "application") for path in (ROOT / package).rglob("*.py")),
    ]
    for path in paths:
        parts = path.relative_to(ROOT).with_suffix("").parts
        if parts[-1] == "__init__" and parts[:-1] != ("application",):
            continue
        name = ".".join(parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        yield name, tree


def import_names(name, tree):
    package = f"{PACKAGE}.{name}".rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                yield node.module
            elif node.module:
                yield resolve_name("." * node.level + node.module, package)
            else:
                for alias in node.names:
                    yield resolve_name("." * node.level + alias.name, package)


def local_imports(imports):
    return {dependency.removeprefix(PACKAGE + ".") for dependency in imports if dependency.startswith(PACKAGE + ".")}


def test_runtime_module_graph_has_no_cycles():
    graph = {name: local_imports(import_names(name, tree)) for name, tree in runtime_modules()}
    checked = set()

    def visit(name, parents):
        assert name not in parents, " → ".join([*parents, name])
        if name in checked:
            return
        for child in sorted(graph.get(name, ())):
            visit(child, (*parents, name))
        checked.add(name)

    for module in graph:
        visit(module, ())


def test_core_has_no_platform_or_rendering_imports():
    for name, tree in runtime_modules():
        if name not in DOMAIN:
            continue
        dependencies = set(import_names(name, tree))
        forbidden = {dep for dep in dependencies if dep.split(".")[0] in {"astrbot", "aiocqhttp", "playwright", "PIL", "jinja2"}}
        assert not forbidden, (name, forbidden)
        assert local_imports(dependencies) <= DOMAIN, (name, local_imports(dependencies) - DOMAIN)


def test_presentation_has_no_direct_database_operations():
    sql_methods = {"connect", "execute", "executemany", "executescript", "commit", "rollback"}
    for name, tree in runtime_modules():
        if name not in PRESENTATION:
            continue
        dependencies = set(import_names(name, tree))
        assert "sqlite3" not in dependencies
        assert "database" not in local_imports(dependencies)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in sql_methods, (name, node.lineno, node.func.attr)


def test_checkin_application_depends_only_on_data_contracts():
    allowed = {"dataclasses", "datetime", "typing"}
    modules = {name: set(import_names(name, tree)) for name, tree in runtime_modules() if name.startswith("application.")}
    assert "application.checkin" in modules
    for name, dependencies in modules.items():
        forbidden = {dep for dep in dependencies if dep not in allowed and not dep.startswith(PACKAGE + ".application.")}
        assert not forbidden, (name, forbidden)


def test_entry_imports_only_adapters_configuration_and_runtime():
    tree = dict(runtime_modules())["main"]
    for name in local_imports(import_names("main", tree)):
        assert name in {"config", "runtime"} or name.startswith("adapters."), name

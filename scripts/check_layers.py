"""The import rules of ARMS's layers. Exits 1, listing every import that breaks them; CI runs it on each push.

ARMS is one Django project whose apps sit in layers. A module may import its own app, the layers below its own and,
for a portal, nothing of another portal:

    Root        config, demo                                      may import anything (settings, URLs, demo data)
    Portals     teachers, registrars, heads, admin_panel, and the sign-in pages of accounts (views, views_account, urls)
    Domain      analytics, ml_engine                              what the portals share: Poro AI, forecasts, learner records
    Data        academics, students, enrollment, grades, attendance, scheduling, documentation, audit, communication,
                assessments, evaluation, personnel, promotion, transfers
    Identity    accounts (everything but its pages): the user profile, roles, sign-in services
    Foundation  core, configuration

Imports inside functions count too: an import that is lazy is still a dependency. Migrations and tests are not
checked. ALLOWED lists the few imports that break a rule on purpose, each with its reason.

Usage: python scripts/check_layers.py   (from the repository root; needs only Python)
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LAYERS = {
    'foundation': ('core', 'configuration'),
    'identity': ('accounts',),
    'data': ('academics', 'students', 'enrollment', 'grades', 'attendance', 'scheduling', 'documentation', 'audit',
             'communication', 'assessments', 'evaluation', 'personnel', 'promotion', 'transfers'),
    'domain': ('analytics', 'ml_engine'),
    'portal': ('teachers', 'registrars', 'heads', 'admin_panel'),
    'root': ('config', 'demo'),
}
RANK = {name: rank for rank, name in enumerate(LAYERS)}
APP_LAYER = {app: layer for layer, apps in LAYERS.items() for app in apps}
ACCOUNTS_PAGES = ('accounts.views', 'accounts.views_account', 'accounts.urls')   # the portal part of accounts

# (importing module, imported module): why the rule is broken on purpose
ALLOWED = {}


def unit(module):
    """(the app or portal a module belongs to, its layer); None outside the apps."""
    app = module.split('.')[0]
    if app not in APP_LAYER:
        return None
    if app == 'accounts' and any(module == p or module.startswith(p + '.') for p in ACCOUNTS_PAGES):
        return 'accounts-pages', 'portal'
    return app, APP_LAYER[app]


def module_name(path):
    parts = list(path.with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def imports(path, module):
    """(line, imported module) of every import in the file, relative ones resolved."""
    tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
    package = module if path.name == '__init__.py' else module.rpartition('.')[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split('.')
                base = base[:len(base) - (node.level - 1)]
                target = '.'.join(base + ([node.module] if node.module else []))
            else:
                target = node.module
            # 'from accounts import views' imports the module accounts.views
            for alias in node.names:
                yield node.lineno, f'{target}.{alias.name}' if unit(f'{target}.{alias.name}') != unit(target) else target


def checked_files():
    tracked = subprocess.run(['git', 'ls-files', '*.py'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    for name in tracked.splitlines():
        path = Path(name)
        if path.parts[0] not in APP_LAYER or 'migrations' in path.parts or 'tests' in path.parts \
                or path.name.startswith('test') or not (ROOT / path).exists():
            continue
        yield path


def problems():
    found = {}                                          # one line per import statement and module, in file order
    for path in checked_files():
        module = module_name(path)
        source = unit(module)
        for line, target in imports(ROOT / path, module):
            imported = unit(target)
            if imported is None or imported[0] == source[0] or (module, target) in ALLOWED:
                continue
            (src_app, src_layer), (dst_app, dst_layer) = source, imported
            if src_layer == 'portal' and dst_layer == 'portal':
                found[(path, line, target)] = f'{path.as_posix()}:{line}: portal {src_app} imports portal {dst_app} ({target})'
            elif RANK[dst_layer] > RANK[src_layer]:
                found[(path, line, target)] = f'{path.as_posix()}:{line}: {src_layer} {src_app} imports {dst_layer} {dst_app} ({target})'
    return list(found.values())


def main():
    found = problems()
    for p in found:
        print(p)
    print(f'{len(found)} import{"" if len(found) == 1 else "s"} against the layer rules' if found
          else 'Layer rules: every import is in its place.')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())

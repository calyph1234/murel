"""Python の調べ役。標準ライブラリの ast で、関数の目次（.pyi）と、定義と呼び出しの食い違いを出す。

調べるのは、このリポジトリの中で定義した関数・クラスへの呼び出しだけ（標準ライブラリなどは見ない）。
形が実行時に変わりうるもの（デコレーター付きの関数、__init__ のないクラス、*args・**kwargs で渡す呼び出し、
sys.modules を書き換える互換の入口や __getattr__ を持つモジュール）は、誤った指摘を出さないよう、調べずに飛ばす。
"""
import ast
from dataclasses import dataclass
from pathlib import PurePosixPath

from murel.lint import Finding
from murel.lint.dependency import Dependency

PATTERN = "*.py"
KIND_ARGUMENTS = "引数が合わない"
KIND_MISSING = "ない名前を使っている"
KIND_SYNTAX = "読めないファイル"


@dataclass(frozen=True)
class Signature:
    """関数の受け取り方。self・cls を除いた形。positional_only_list は、名前では渡せない引数（/ より前）。"""
    positional_list: tuple
    positional_only_list: tuple
    required_count: int
    keyword_only_list: tuple
    required_keyword_list: tuple
    has_varargs: bool
    has_kwargs: bool


def module_name(path):
    """murel/review/ai.py → murel.review.ai、murel/lint/__init__.py → murel.lint"""
    part_list = PurePosixPath(path).with_suffix("").parts
    return ".".join(part_list[:-1] if part_list[-1] == "__init__" else part_list)


def signature_of(node, skip_first=False):
    arguments = node.args
    positional = [argument.arg for argument in arguments.posonlyargs + arguments.args]
    positional_only = [argument.arg for argument in arguments.posonlyargs]
    if skip_first and positional:
        positional = positional[1:]
        positional_only = positional_only[1:]
    required = len(arguments.posonlyargs + arguments.args) - len(arguments.defaults) - (1 if skip_first else 0)
    keyword_only = [argument.arg for argument in arguments.kwonlyargs]
    required_keyword = [argument.arg for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults)
                        if default is None]
    return Signature(tuple(positional), tuple(positional_only), max(required, 0), tuple(keyword_only), tuple(required_keyword),
                     arguments.vararg is not None, arguments.kwarg is not None)


def first_doc_line(node):
    doc = ast.get_docstring(node) or ""
    return doc.strip().split("\n", 1)[0]


class Module:
    """1ファイルぶんの定義と import。"""

    def __init__(self, path, tree):
        self.path = path
        self.name = module_name(path)
        self.tree = tree
        self.function = {}   # 名前 → (Signature または None（調べない）, 行)
        self.defined = set()  # トップレベルで定義・代入・import した名前
        self.imported = {}   # 名前 → 指す先の「モジュール名.名前」またはモジュール名
        for node in tree.body:
            self.read_top(node)
        # 中身が実行時に決まるモジュール（互換の入口など）。名前の有無も引数も調べない。
        self.dynamic = "__getattr__" in self.function or any(
            isinstance(node, ast.Subscript) and ast.unparse(node.value) == "sys.modules"
            and isinstance(node.ctx, ast.Store) for node in ast.walk(tree))

    def read_top(self, node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.defined.add(node.name)
            self.function[node.name] = (None if node.decorator_list else signature_of(node), node.lineno)
        elif isinstance(node, ast.ClassDef):
            self.defined.add(node.name)
            init = next((item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == "__init__"),
                        None)
            checkable = init is not None and not node.decorator_list and not init.decorator_list
            self.function[node.name] = (signature_of(init, skip_first=True) if checkable else None, node.lineno)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            target_list = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in target_list:
                for name in ast.walk(target):
                    if isinstance(name, ast.Name):
                        self.defined.add(name.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                self.defined.add(local)
                self.imported[local] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            base = self.absolute(node)
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                self.defined.add(local)
                self.imported[local] = f"{base}.{alias.name}"
        elif isinstance(node, (ast.If, ast.Try)):
            # if・try の中の定義や import も、トップレベルの名前として数える。
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.stmt):
                    self.read_top(child)
            for handler in getattr(node, "handlers", []):
                for child in handler.body:
                    self.read_top(child)

    def absolute(self, node):
        """from . import x のような相対の import を、モジュール名に直す。"""
        if not node.level:
            return node.module or ""
        package = self.name.split(".")
        if not self.path.endswith("__init__.py"):
            package = package[:-1]
        package = package[:len(package) - node.level + 1]
        return ".".join(package + ([node.module] if node.module else []))


class Project:
    """リポジトリ全体の Python の定義。"""

    def __init__(self, source):
        self.module = {}
        self.finding_list = []
        for path in source.paths(PATTERN):
            try:
                tree = ast.parse(source.read(path), filename=path)
            except (SyntaxError, ValueError) as error:
                self.finding_list.append(Finding(path, getattr(error, "lineno", None) or 1, KIND_SYNTAX, str(error)))
                continue
            module = Module(path, tree)
            self.module[module.name] = module

    def resolve(self, dotted):
        """「モジュール名.名前」を、(モジュール, 名前) か (モジュール, None)（モジュールそのもの）にする。"""
        if dotted in self.module:
            return self.module[dotted], None
        parent, _, name = dotted.rpartition(".")
        if parent in self.module:
            return self.module[parent], name
        return None, None


def check_call(call, signature):
    """呼び出しが、受け取り方に合うか。合わなければ理由、合えば None。"""
    if any(isinstance(argument, ast.Starred) for argument in call.args) or any(
            keyword.arg is None for keyword in call.keywords):
        return None  # *list・**dict で渡すと、数が実行時まで分からない
    given_list = [keyword.arg for keyword in call.keywords]
    if len(call.args) > len(signature.positional_list) and not signature.has_varargs:
        return f"順番で渡せるのは {len(signature.positional_list)} 個までだが、{len(call.args)} 個渡している"
    filled = set(signature.positional_list[:len(call.args)])
    for name in given_list:
        if name in signature.positional_only_list and not signature.has_kwargs:
            return f"{name} は順番でしか渡せないが、名前で渡している"
        if name in filled:
            return f"{name} を、順番と名前の両方で渡している"
        if name not in signature.positional_list and name not in signature.keyword_only_list and not signature.has_kwargs:
            return f"{name} という引数はない"
    filled |= set(given_list)
    missing_list = [name for name in signature.positional_list[:signature.required_count] if name not in filled]
    missing_list += [name for name in signature.required_keyword_list if name not in filled]
    if missing_list:
        return f"必要な引数 {', '.join(missing_list)} を渡していない"
    return None


def check_module(project, module):
    finding_list = []
    for node in ast.walk(module.tree):
        if isinstance(node, ast.ImportFrom):
            base = module.absolute(node)
            target = project.module.get(base)
            for alias in node.names:
                if target is None or target.dynamic or alias.name == "*":
                    continue
                if alias.name not in target.defined and f"{base}.{alias.name}" not in project.module:
                    finding_list.append(Finding(module.path, node.lineno, KIND_MISSING,
                                                f"{base} に {alias.name} がない"))
        if not isinstance(node, ast.Call):
            continue
        dotted = called_name(module, node.func)
        if dotted is None:
            continue
        target, name = project.resolve(dotted)
        if target is None or name is None or target.dynamic:
            continue
        if name not in target.defined:
            if f"{target.name}.{name}" not in project.module:
                finding_list.append(Finding(module.path, node.lineno, KIND_MISSING, f"{target.name} に {name} がない"))
            continue
        signature, _ = target.function.get(name, (None, 0))
        if signature is None:
            continue
        reason = check_call(node, signature)
        if reason:
            finding_list.append(Finding(module.path, node.lineno, KIND_ARGUMENTS, f"{target.name}.{name}：{reason}"))
    return finding_list


def called_name(module, func):
    """呼び出している先を「モジュール名.名前」にする。このモジュールの名前でも、import した名前でもなければ None。"""
    if isinstance(func, ast.Name):
        if func.id in module.imported:
            return module.imported[func.id]
        if func.id in module.function:
            return f"{module.name}.{func.id}"
        return None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in module.imported:
        return f"{module.imported[func.value.id]}.{func.attr}"
    return None


def check(source):
    project = Project(source)
    finding_list = list(project.finding_list)
    for module in project.module.values():
        finding_list += check_module(project, module)
    return sorted(set(finding_list), key=lambda finding: (finding.path, finding.line, finding.message))


def stub_line(node, indent=""):
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    returns = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    doc = first_doc_line(node)
    decorator = "".join(f"{indent}@{ast.unparse(item)}\n" for item in node.decorator_list)
    return f"{decorator}{indent}{prefix} {node.name}({ast.unparse(node.args)}){returns}: ..." + (f"  # {doc}" if doc else "")


def stub(module):
    """1ファイルぶんの .pyi。中身は書かず、名前・引数・戻り値の型・定数の名前と、説明の1行だけ。"""
    line_list = [f"# {module.path}"]
    doc = first_doc_line(module.tree)
    if doc:
        line_list.append(f"# {doc}")
    for node in module.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            line_list.append(stub_line(node))
        elif isinstance(node, ast.ClassDef):
            base_text = f"({', '.join(ast.unparse(base) for base in node.bases)})" if node.bases else ""
            doc = first_doc_line(node)
            line_list.append(f"class {node.name}{base_text}:" + (f"  # {doc}" if doc else ""))
            method_list = [stub_line(item, "    ") for item in node.body
                           if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
            line_list += method_list or ["    ..."]
        elif isinstance(node, ast.Assign) and all(isinstance(target, ast.Name) and target.id.isupper()
                                                  for target in node.targets):
            line_list += [f"{target.id}: ..." for target in node.targets]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id.isupper():
            line_list.append(f"{node.target.id}: {ast.unparse(node.annotation)}")
    return "\n".join(line_list) + "\n"


def signatures(source):
    project = Project(source)
    return "\n".join(stub(module) for module in sorted(project.module.values(), key=lambda module: module.path))


def part_of(name, package):
    """murel.review.ai → review（package が foo.bar なら foo.bar.cli → cli）。package の外なら None。"""
    return name[len(package) + 1:].split(".")[0] if name.startswith(package + ".") else None


def imported_modules(module, node, package):
    """import 文が指すモジュール名の一覧。from murel import cli は murel.cli として数える。"""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        base = module.absolute(node)
        return [f"{base}.{alias.name}" for alias in node.names] if base == package else [base]
    return []


def parts(source, package):
    part_path = {}
    for module in sorted(Project(source).module.values(), key=lambda module: module.path):
        part = part_of(module.name, package)
        if part is not None:
            part_path.setdefault(part, module.path)
    return part_path


def dependencies(source, package):
    """部品どうしの依存。関数の中の import も数える。同じ部品の中の import は数えない。"""
    dependency_list = []
    for module in Project(source).module.values():
        part = part_of(module.name, package)
        if part is None:
            continue
        for node in ast.walk(module.tree):
            for name in imported_modules(module, node, package):
                target = part_of(name, package)
                if target is not None and target != part:
                    dependency_list.append(Dependency(part, target, module.path, node.lineno))
    return sorted(dependency_list, key=lambda item: (item.path, item.line, item.target))


def stub_map(source):
    return {module.path: stub(module) for module in Project(source).module.values()}


def file_edges(source):
    """(使う側のパス, 使われる側のパス)。関数の中の import も数える。from a import b は、b がモジュールなら b を指す。"""
    project = Project(source)
    edge_set = set()
    for module in project.module.values():
        for node in ast.walk(module.tree):
            if isinstance(node, ast.Import):
                name_list = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = module.absolute(node)
                name_list = [f"{base}.{alias.name}" for alias in node.names]
            else:
                continue
            for name in name_list:
                target, _ = project.resolve(name)
                if target is not None and target.path != module.path:
                    edge_set.add((module.path, target.path))
    return edge_set

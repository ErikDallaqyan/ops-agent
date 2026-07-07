import ast
import operator
import threading

from app.config import config


_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

_ALLOWED_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "pow": pow,
    "int": int,
    "float": float,
}

_local = threading.local()


def _eval_node(node: ast.AST) -> float:
    depth = getattr(_local, "depth", 0)
    _local.depth = depth + 1
    if _local.depth > config.calc_max_recursion_depth:
        _local.depth = 0
        raise ValueError("Expression too deeply nested")
    try:
        return _eval_node_impl(node)
    finally:
        _local.depth -= 1
        if _local.depth < 0:
            _local.depth = 0


def _eval_node_impl(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError(f"Unsupported constant: {node.value}")
    if isinstance(node, ast.UnaryOp):
        op = _ALLOWED_OPS.get(type(node.op))
        if op is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return op(_eval_node(node.operand))
    if isinstance(node, ast.BinOp):
        op = _ALLOWED_OPS.get(type(node.op))
        if op is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        if isinstance(node.op, ast.Pow):
            right = _eval_node(node.right)
            if isinstance(right, (int, float)) and abs(right) > config.max_pow_exponent:
                raise ValueError(f"Exponent too large: {right} > {config.max_pow_exponent}")
        return op(_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.Call):
        func_name = getattr(node.func, "id", None)
        if func_name is None or func_name not in _ALLOWED_FUNCS:
            raise ValueError(f"Unsupported function: {func_name}")
        args = [_eval_node(arg) for arg in node.args]
        kwargs = {kw.arg: _eval_node(kw.value) for kw in node.keywords}
        if func_name == "pow":
            if len(args) >= 2 and isinstance(args[1], (int, float)) and abs(args[1]) > config.max_pow_exponent:
                raise ValueError(f"Exponent too large: {args[1]} > {config.max_pow_exponent}")
        return _ALLOWED_FUNCS[func_name](*args, **kwargs)
    if isinstance(node, ast.Compare):
        raise ValueError(
            "calc does not support comparisons (>, <, ==, etc.). "
            "Use calc only for arithmetic. Do comparisons in your own reasoning."
        )
    raise ValueError(f"calc does not support {type(node).__name__}. Use arithmetic only (+, -, *, /, etc.).")


def calculate(expression: str) -> str:
    _local.depth = 0
    try:
        tree = ast.parse(expression.strip(), mode="eval")
        result = _eval_node(tree)
        if isinstance(result, float) and result == int(result):
            return str(int(result))
        return str(result)
    except Exception as e:
        return f"Error: {e}"

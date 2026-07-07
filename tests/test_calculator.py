import threading
from app.calculator import calculate


def test_basic_arithmetic():
    assert calculate("2 + 2") == "4"
    assert calculate("10 - 3") == "7"
    assert calculate("4 * 5") == "20"
    assert calculate("20 / 4") == "5"


def test_float_result():
    assert calculate("10 / 3") == "3.3333333333333335"


def test_int_vs_float():
    assert calculate("8 / 4") == "2"
    assert calculate("7 / 2") == "3.5"


def test_power():
    assert calculate("2 ** 10") == "1024"


def test_power_limited():
    result = calculate(f"2 ** {10001}")
    assert result.startswith("Error:")


def test_pow_function_limited():
    result = calculate(f"pow(2, {10001})")
    assert result.startswith("Error:")


def test_nested():
    assert calculate("(2 + 3) * 4") == "20"


def test_depth_limit():
    # Many additions create deep AST — 60 nested BinOp nodes
    expr = "+".join(["1"] * 60)
    result = calculate(expr)
    assert result.startswith("Error:")


def test_unsupported_compare():
    result = calculate("2 > 1")
    assert result.startswith("Error:")


def test_unsupported_string():
    result = calculate('"hello"')
    assert result.startswith("Error:")


def test_thread_safety():
    errors = []

    def worker():
        for _ in range(50):
            r = calculate("2 + 2")
            if r != "4":
                errors.append(r)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, f"Thread-safety failures: {errors}"


def test_abs():
    assert calculate("abs(-5)") == "5"


def test_round():
    r = calculate("round(3.14159, 2)")
    assert r == "3.14"


def test_min_max():
    assert calculate("min(1, 2, 3)") == "1"
    assert calculate("max(1, 2, 3)") == "3"


def test_empty():
    result = calculate("")
    assert result.startswith("Error:")

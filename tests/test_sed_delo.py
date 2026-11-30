import asyncio
from backend.app.main import sed_delo_check, SedDeloCheckRequest


def test_sed_delo_empty_body():
    res = asyncio.run(sed_delo_check(SedDeloCheckRequest(rcpd_id="01-01/1", body="   ")))
    assert res["approved"] is True
    assert res["critical_count"] == 0
    assert res["errors"] == []


def test_sed_delo_single_typo():
    res = asyncio.run(sed_delo_check(SedDeloCheckRequest(
        rcpd_id="07-14/2841",
        correspondent="В городе Хантымансийск",
        body="Просим направить отчёт по завершению работ."
    )))
    assert res["approved"] is False
    assert res["critical_count"] >= 2
    assert any(e["suggested_text"] == "Ханты-Мансийск" for e in res["errors"])


if __name__ == "__main__":
    test_sed_delo_empty_body()
    test_sed_delo_single_typo()
    print("ALL SED DELO SMOKE TESTS PASSED!")

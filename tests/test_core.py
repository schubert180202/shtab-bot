"""Проверка логики без Telegram: python -m pytest tests"""
from datetime import date, datetime
from pathlib import Path

import pytest

from shtab_bot import core
from shtab_bot.badwords import contains_bad_word
from shtab_bot.passport import render_passport

SEED = Path(__file__).resolve().parent.parent / "data" / "residents.json"
TUE = date(2026, 12, 29)  # вторник, день Мастерской
SAT = date(2027, 1, 2)
SUN = date(2027, 1, 3)


@pytest.fixture
def store():
    s = core.Store(":memory:")
    s.seed_from_map_json(SEED)
    return s


def test_seed(store):
    counts = store.count_by_camp()
    assert counts == {"N": 20, "S": 2, "P": 0}
    ultra = store.by_nick_exact("Ультрамарин")[0]
    assert ultra.address == "С-РЗ-1-01"
    assert store.by_nick_exact("Смерть")[0].address == "С-РЗ-1-05"
    assert store.by_nick_exact("Тамерлан")[0].address == "Ю-СТ-1-01"
    assert store.get_setting("subscribers") == {"N": 61, "S": 173, "P": 0}


def test_search_similar_spellings(store):
    top = store.search("Почи")[0][0]
    assert top.nick == "Pocji_47"
    assert store.search("pocji")[0][0].nick == "Pocji_47"
    assert store.search("ромзик")[0][0].nick == "Romzik"
    assert store.search("ультрамарин")[0] == (store.by_nick_exact("Ультрамарин")[0], 1.0)
    assert store.search("матвей")[0][0].nick == "Матвей 67"
    assert store.search("тони старк")[0][0].nick == "Тони Старк"
    assert store.search("yuto hub")[0][0].nick == "yuto_hub"
    assert store.search("zzzzqqq") == []


def test_validate_nick():
    assert core.validate_nick("Ультрамарин") is None
    assert core.validate_nick("Матвей 67") is None
    assert core.validate_nick("a") is not None
    assert core.validate_nick("x" * 30) is not None
    assert "телефон" in core.validate_nick("+996 555 123 456")
    assert core.validate_nick("t.me/spam") is not None
    assert core.validate_nick("@nick") is not None
    assert core.validate_nick("сука228") is not None
    assert core.validate_nick("CYKA") is not None
    assert core.validate_nick("х_у_й") is not None


def test_badwords_no_false_alarm_on_seed():
    import json
    data = json.loads(SEED.read_text(encoding="utf-8"))
    for districts in data["people"].values():
        for nicks in districts.values():
            for n in nicks:
                assert not contains_bad_word(n), n
    for ok in ["Глеб", "Команда", "Хлебушек", "Небо", "Тамерлан", "Sasha", "Scout"]:
        assert not contains_bad_word(ok), ok


def test_district_for_day(store):
    assert store.district_for_day("N", date(2027, 1, 4)) == "СТ"   # пн
    assert store.district_for_day("N", TUE) == "МС"
    assert store.district_for_day("N", date(2026, 12, 30)) == "ЛЗ"
    assert store.district_for_day("N", date(2026, 12, 31)) == "КС"
    assert store.district_for_day("N", date(2027, 1, 1)) == "РЗ"
    # выходные: самый маленький район Севера — Лазарет (3) и Кухня (3), берём первый
    assert store.district_for_day("N", SAT) == "ЛЗ"
    # у Юга пустые МС, ЛЗ, КС — первый из них
    assert store.district_for_day("S", SUN) == "МС"


def test_join_flow_and_address(store):
    now = datetime(2026, 12, 29, 12, 0)
    app = store.create_application(111, "N", "Новичок", now)
    with pytest.raises(ValueError):  # вторая заявка, пока первая ждёт
        store.create_application(111, "N", "Другой", now)
    with pytest.raises(ValueError):  # ник уже есть
        store.create_application(222, "N", "romzik", now)
    res = store.approve_application(app, TUE)
    # Мастерская Севера: 4 человека, значит место 05 в звене 1
    assert res.address == "С-МС-1-05"
    assert res.tg_id == 111 and res.created_by_tg == 111
    assert core.compute_rank(res.arrived_on, None, TUE) == "новенький"
    assert core.compute_rank(res.arrived_on, None, SAT) == "житель"
    assert core.compute_rank(res.arrived_on, None, date(2027, 1, 12)) == "бывалый"
    assert core.compute_rank(res.arrived_on, None, date(2027, 1, 28)) == "ветеран"
    with pytest.raises(ValueError):
        store.approve_application(app, TUE)


def test_squad_overflow_opens_next_squad(store):
    now = datetime(2026, 12, 29, 12, 0)
    addrs = []
    for i in range(12):
        app = store.create_application(1000 + i, "N", f"Боец{i}", now)
        addrs.append(store.approve_application(app, TUE).address)
    # в МС было 4, места 05–10 в звене 1, дальше звено 2
    assert addrs[0] == "С-МС-1-05"
    assert addrs[5] == "С-МС-1-10"
    assert addrs[6] == "С-МС-2-01"
    assert addrs[-1] == "С-МС-2-06"


def test_saturday_arrival_waits_next_smotr(store):
    app = store.create_application(5, "S", "Субботний", datetime(2027, 1, 2, 10))
    res = store.approve_application(app, SAT)
    assert res.address == "Ю-МС-1-01"
    assert core.compute_rank(res.arrived_on, None, SUN) == "новенький"
    assert core.compute_rank(res.arrived_on, None, date(2027, 1, 9)) == "житель"


def test_link_and_delete(store):
    now = datetime(2026, 12, 29, 12)
    ultra = store.by_nick_exact("Ультрамарин")[0]
    store.link_tg(ultra.id, 42)
    with pytest.raises(ValueError):  # чужой аккаунт не перехватит
        store.link_tg(ultra.id, 43)
    # записан до бота -> удаление через штаб
    status, del_id = store.request_delete(42, now)
    assert status == "requested"
    assert store.get(ultra.id) is not None
    store.resolve_deletion(del_id, approve=True)
    assert store.get(ultra.id) is None
    # свою запись из бота удаляет сразу
    app = store.create_application(77, "N", "Сам себе", now)
    res = store.approve_application(app, TUE)
    assert store.request_delete(77, now) == ("deleted", None)
    assert store.get(res.id) is None
    assert store.request_delete(77, now) == ("none", None)


def test_my_day_and_battle(store):
    ultra = store.by_nick_exact("Ультрамарин")[0]
    text = core.my_day_text(store, ultra, TUE)
    assert "Разведка" in text and "в пятницу, 1 января" in text
    store.set_setting("duty", {"N-РЗ": [1]})
    assert "твоё звено дежурит" in core.my_day_text(store, ultra, TUE)
    fri = core.my_day_text(store, ultra, date(2027, 1, 1))
    assert "Твой день в серии: сегодня" in fri
    b = core.battle_text(store)
    assert "Север (YouTube): 61 житель" in b and "Юг (Instagram): 173 жителя" in b
    assert "Плотина (ТикТок): ждёт первых жителей" in b and "Впереди Юг" in b


def test_move_and_export(store):
    smert = store.by_nick_exact("Смерть")[0]
    moved = store.move_resident(smert.id, "ЛЗ")
    assert moved.address == "С-ЛЗ-1-04"
    csv_text = store.export_csv(TUE)
    assert "С-ЛЗ-1-04" in csv_text and csv_text.count("\n") == 23


def test_passport_png(store):
    ultra = store.by_nick_exact("Ультрамарин")[0]
    png = render_passport(core.passport_fields(store, ultra, TUE))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 20000

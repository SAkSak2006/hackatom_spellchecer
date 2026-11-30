import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from backend.app.services.pipeline import check_document_pipeline

UNSEEN_SAMPLE_LETTER = """Департамент дорожного хозяйства и транспорта Ханты-Мансийского автономного округа – Югры
628011, Ханты-Мансийский автономный округ – Югра, г. Сургут, ул. Ленина, д. 12
Телефон: 8(0000)555-01-11

№ 18-04/912 от 28.11.2026г.
Прокурору округа Рябинину В.И.
Копия: Заречинскому Виктору Станислававичу

Уважаемые руководитель!

Информируем что в п. Горноправдинск и с. Саранпуаль завершены мероприятия по обследованию мостовых переходов .
Отчётные ведомости,приложенные к письму, подготовлены согласно графика выездов.
В тоже время по завершению проверки материалы будут направлены в Департамент региональной безопастности и АУ «Институт развития образования» (ЮНИИИТ).

С уважением,
Тихомирову Глебу Олеговичу и Озерской Елене Вадимовне
Исполнитель: Сединых Павел Дмитриевич
"""


def test_unseen_errors():
    errors = check_document_pipeline(UNSEEN_SAMPLE_LETTER)
    found = [(e.type, e.error_text, e.suggested_text) for e in errors]
    print(f"Found {len(errors)} errors on unseen letter:")
    for t, err, sug in found:
        print(f"  [{t}] \"{err}\" -> \"{sug}\"")

    # Проверяем, что найдены новые ошибки, которых не было в этой комбинации в датасете
    err_texts = {e.error_text for e in errors}
    expected_caught = {
        "28.11.2026г.",
        "Заречинскому Виктору Станислававичу",
        "Уважаемые руководитель",
        "Информируем",
        "Саранпуаль",
        "переходов .",
        "ведомости,приложенные",
        "графика",
        "В тоже время",
        "по завершению",
    }
    missing = expected_caught - err_texts
    assert not missing, f"Missed expected errors: {missing}"

    # Проверяем, что валидные склонения НЕ попали в ошибки (0 ложных срабатываний на них)
    false_positives_check = {
        "Рябинину В.И.",
        "Горноправдинск",
        "Тихомирову Глебу Олеговичу",
        "Озерской Елене Вадимовне",
        "Сединых Павел Дмитриевич",
    }
    bad_fps = false_positives_check & err_texts
    assert not bad_fps, f"False positives on valid inflected entities: {bad_fps}"
    print("ALL UNSEEN ERROR ASSERTIONS PASSED!")


if __name__ == "__main__":
    test_unseen_errors()

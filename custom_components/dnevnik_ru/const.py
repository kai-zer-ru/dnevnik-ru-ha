"""Константы интеграции Dnevnik.ru."""
from typing import Final

DOMAIN: Final = "dnevnik_ru"
# Неофициальная интеграция: в карточке устройства автор, не ООО «Дневник.ру».
MANUFACTURER: Final = "kai-zer-ru"
# Держать равным полю homeassistant в hacs.json (scripts/ha-ci-matrix.py).
MINIMUM_HA_VERSION: Final = "2026.8.0"

API_BASE_URL: Final = "https://api.dnevnik.ru/v2.0"
LOGIN_URL: Final = "https://login.dnevnik.ru/login"
OAUTH_URL: Final = (
    "https://login.dnevnik.ru/oauth2?response_type=token"
    "&client_id=b8006d75-70a9-4291-885c-13d8511bb2ae"
    "&scope=CommonInfo,EducationalInfo"
)
# hassfest не пропускает сырые URL в переводах — подставляются в описании шага.
TOKEN_DESCRIPTION_PLACEHOLDERS: Final = {
    "login_url": LOGIN_URL,
    "oauth_url": OAUTH_URL,
}
REQUEST_TIMEOUT: Final = 30

# Ключи конфигурации
CONF_ACCESS_TOKEN: Final = "access_token"
CONF_SCHOOL_ID: Final = "school_id"
CONF_UPDATE_INTERVAL_MIN: Final = "update_interval_min"
CONF_QUIET_HOURS: Final = "quiet_hours"

# Данные записи (заполняются config flow, пользователем не меняются)
CONF_PERSON_ID: Final = "person_id"
CONF_PERSON_NAME: Final = "person_name"
CONF_SCHOOL_NAME: Final = "school_name"

DEFAULT_UPDATE_INTERVAL_MIN: Final = 15

# Тихие часы: локальное время [start, end), в котором циклы пропускаются
QUIET_HOURS_START: Final = 0
QUIET_HOURS_END: Final = 6

# Средний балл четверти меняется редко: не запрашивать его каждые 15 минут.
PERIOD_AVG_REFRESH_HOURS: Final = 6

# Обязательная роль токена
STUDENT_ROLE: Final = "EduStudent"

# Тексты ДЗ-заглушек, которые фильтруются
EMPTY_HW_TEXTS: Final = {"", "-", "_"}

# Расшифровка mood для человекочитаемых атрибутов
MOOD_MAP: Final = {
    "Excellent": "отлично",
    "Good": "хорошо",
    "Average": "средне",
    "Bad": "плохо",
}

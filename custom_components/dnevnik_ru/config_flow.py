"""UI-настройка интеграции Dnevnik.ru."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
)

from .const import (
    CONF_PERSON_ID,
    CONF_PERSON_NAME,
    CONF_SCHOOL_ID,
    CONF_SCHOOL_NAME,
    DOMAIN,
    TOKEN_DESCRIPTION_PLACEHOLDERS,
)
from .coordinator import DnevnikApiError, DnevnikAuthError, DnevnikClient

_INTERVALS: dict[int, str] = {
    5: "Каждые 5 минут",
    15: "Каждые 15 минут",
    30: "Каждые 30 минут",
    60: "Каждый час",
}


def _selector_options(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"value": value, "label": label} for value, label in pairs]


def _interval_selector(extra: dict[int, str] | None = None) -> SelectSelector:
    merged = {**{str(k): v for k, v in _INTERVALS.items()}, **{str(k): v for k, v in (extra or {}).items()}}
    return SelectSelector(
        SelectSelectorConfig(options=_selector_options(list(merged.items())), mode="dropdown")
    )


def _extract_persons(me: Any) -> list[dict[str, Any]]:
    """Достаёт список детей из ответа /users/me.

    У токена ученика персона — сам пользователь (personId на верхнем уровне).
    У токена родителя дети лежат в children/contextPersons.
    """
    if not isinstance(me, dict):
        return []

    contexts: list[Any] = [me]
    if isinstance(me.get("context"), dict):
        contexts.append(me["context"])

    candidates: list[dict[str, Any]] = []
    for src in contexts:
        for key in ("children", "contextPersons"):
            val = src.get(key)
            if isinstance(val, list):
                candidates.extend(p for p in val if isinstance(p, dict))
            elif isinstance(val, dict):
                candidates.extend(p for p in val.values() if isinstance(p, dict))

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in candidates:
        pid = p.get("personId") or p.get("person") or p.get("id")
        if pid is None or str(pid) in seen:
            continue
        seen.add(str(pid))
        result.append(p)
    if result:
        return result

    # детей нет — персона это сам пользователь (токен ученика)
    self_pid = me.get("personId") or me.get("person") or me.get("id")
    return [me] if self_pid is not None else []


def _person_label(p: dict[str, Any]) -> str:
    name = p.get("shortName") or " ".join(
        x for x in (p.get("firstName"), p.get("lastName")) if x
    )
    return name or p.get("nickName") or str(p.get("personId") or p.get("id"))


def _person_id(p: dict[str, Any]) -> str:
    return str(p.get("personId") or p.get("person") or p.get("id") or "")

def _extract_token(raw: Any) -> str:
    """Принимает и голый токен, и oauth2-ссылку целиком.

    response_type=token кладёт access_token во фрагмент URL (после #),
    поэтому parse_qs по query его не видит — режем по разделителям напрямую.
    """
    raw = str(raw).strip()
    if "access_token=" not in raw:
        return raw
    tail = raw.split("access_token=", 1)[1]
    return tail.split("&", 1)[0].strip()

def _schools_from_groups(raw: Any) -> list[tuple[str, str]]:
    """Извлекает все организации из ответа /persons/{id}/edu-groups.

    Возвращает [(school_id, метка)] по одной записи на школу,
    отсортированные по свежести учебного года.
    """
    items = raw if isinstance(raw, list) else []
    by_school: dict[str, tuple[int, str]] = {}
    for g in items:
        if not isinstance(g, dict) or g.get("type") == "Subgroup":
            continue
        sid = g.get("schoolID") or g.get("schoolId_str") or g.get("schoolId") or g.get("school_id")
        if sid is None:
            continue
        sid = str(sid)
        year = int(g.get("studyyear") or 0)
        name = str(g.get("name") or g.get("fullName") or sid)
        prev = by_school.get(sid)
        if prev is None or year > prev[0]:
            by_school[sid] = (year, name)
    ranked = sorted(by_school.items(), key=lambda kv: kv[1][0], reverse=True)
    return [(sid, name) for sid, (_year, name) in ranked]



class DnevnikConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Шаги: токен → ребёнок (если их несколько) → организация → частота опроса."""

    VERSION = 1

    def __init__(self) -> None:
        self._token: str = ""
        self._persons: list[dict[str, Any]] = []
        self._person: dict[str, Any] = {}
        self._school_id: str = ""
        self._school_name: str = ""
        self._school_names: dict[str, str] = {}

    def _make_client(self) -> DnevnikClient:
        return DnevnikClient(async_get_clientsession(self.hass), self._token)

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = _extract_token(user_input[CONF_ACCESS_TOKEN])
            client = DnevnikClient(async_get_clientsession(self.hass), token)
            try:
                me = await client.users_me()
            except DnevnikAuthError:
                errors["base"] = "invalid_auth"
            except DnevnikApiError:
                errors["base"] = "cannot_connect"
            else:
                self._persons = _extract_persons(me)
                if not self._persons:
                    errors["base"] = "no_persons"
                else:
                    self._token = token
                    if len(self._persons) == 1:
                        self._person = self._persons[0]
                        return await self.async_step_school()
                    return await self.async_step_person()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ACCESS_TOKEN): str}),
            errors=errors,
            description_placeholders=dict(TOKEN_DESCRIPTION_PLACEHOLDERS),
        )

    async def async_step_person(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._person = self._persons[int(user_input["person_index"])]
            return await self.async_step_school()

        options = [
            f"{_person_label(p)} ({_person_id(p)})" for p in self._persons
        ]
        return self.async_show_form(
            step_id="person",
            data_schema=vol.Schema(
                {
                    vol.Required("person_index"): vol.In(
                        {str(i): label for i, label in enumerate(options)}
                    )
                }
            ),
        )

    async def async_step_school(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            self._school_id = str(user_input[CONF_SCHOOL_ID])
            self._school_name = self._school_names.get(self._school_id, "")
            return await self.async_step_polling()

        try:
            client = self._make_client()
            raw = await client.person_edu_groups(_person_id(self._person))
        except DnevnikApiError as err:
            if "401" in str(err) or getattr(err, "status", None) == 401:
                errors["base"] = "invalid_auth"
            else:
                errors["base"] = "cannot_connect"
            return self.async_show_form(
                step_id="school",
                data_schema=vol.Schema({vol.Required(CONF_SCHOOL_ID): str}),
                errors=errors,
            )

        schools = _schools_from_groups(raw)
        if not schools:
            return self.async_abort(reason="no_schools")

        self._school_names = {sid: name for sid, name in schools}
        if len(schools) == 1:
            # одна школа — шаг пропускаем, лишний клик не нужен
            return await self.async_step_school({CONF_SCHOOL_ID: schools[0][0]})

        return self.async_show_form(
            step_id="school",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCHOOL_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=_selector_options(
                                [(sid, f"{name} (школа {sid})") for sid, name in schools]
                            ),
                            mode="dropdown",
                        )
                    )
                }
            ),
        )

    async def async_step_polling(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Частота опроса. Часовой пояс берётся из настроек Home Assistant."""
        if user_input is not None:
            await self.async_set_unique_id(f"{DOMAIN}_{_person_id(self._person)}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=_person_label(self._person),
                data={
                    CONF_ACCESS_TOKEN: self._token,
                    CONF_PERSON_ID: _person_id(self._person),
                    CONF_PERSON_NAME: _person_label(self._person),
                    CONF_SCHOOL_ID: self._school_id,
                    CONF_SCHOOL_NAME: self._school_name,
                },
                options=user_input,
            )

        return self.async_show_form(
            step_id="polling",
            data_schema=vol.Schema(
                {
                    vol.Required("update_interval_min", default="15"): vol.All(
                        _interval_selector(), vol.Coerce(int)
                    ),
                    vol.Required("quiet_hours", default=False): bool,
                }
            ),
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        self._entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = _extract_token(user_input[CONF_ACCESS_TOKEN])
            client = DnevnikClient(async_get_clientsession(self.hass), token)
            try:
                await client.users_me()
            except DnevnikAuthError:
                errors["base"] = "invalid_auth"
            except DnevnikApiError:
                errors["base"] = "cannot_connect"
            else:
                assert self._entry is not None
                return self.async_update_reload_and_abort(
                    self._entry, data={**self._entry.data, CONF_ACCESS_TOKEN: token}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_ACCESS_TOKEN): str}),
            errors=errors,
            description_placeholders=dict(TOKEN_DESCRIPTION_PLACEHOLDERS),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> DnevnikOptionsFlow:
        return DnevnikOptionsFlow(config_entry)


class DnevnikOptionsFlow(config_entries.OptionsFlow):
    """Опции: интервал обновления и тихие часы."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = self._entry.options
        current_interval = int(current.get("update_interval_min", 15))
        extra: dict[int, str] = {}
        if current_interval not in _INTERVALS:
            extra[current_interval] = f"Текущее значение ({current_interval} мин)"

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "update_interval_min", default=str(current_interval)
                    ): vol.All(_interval_selector(extra), vol.Coerce(int)),
                    vol.Required(
                        "quiet_hours",
                        default=current.get("quiet_hours", False),
                    ): bool,
                }
            ),
        )

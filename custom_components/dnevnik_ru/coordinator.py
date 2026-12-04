"""Клиент API и координатор данных интеграции Dnevnik.ru."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    API_BASE_URL,
    DOMAIN,
    EMPTY_HW_TEXTS,
    MANUFACTURER,
    MOOD_MAP,
    PERIOD_AVG_REFRESH_HOURS,
    QUIET_HOURS_END,
    QUIET_HOURS_START,
    REQUEST_TIMEOUT,
)
from .store import DnevnikSnapshotStore, DnevnikSeenStore

_LOGGER = logging.getLogger(__name__)
# Живой ответ avg-mark — текст «4,67», не JSON: запятая обрывает разбор числа.
_PLAIN_AVG = re.compile(r"^[0-9]+(?:[.,][0-9]+)?$")


class DnevnikApiError(Exception):
    """Общая ошибка API."""


class DnevnikAuthError(DnevnikApiError):
    """Токен недействителен или отозван (401)."""


class DnevnikRateLimitError(DnevnikApiError):
    """Слишком много запросов (429)."""


class DnevnikClient:
    """Минимальный клиент API Дневник.ру."""

    def __init__(self, session: aiohttp.ClientSession, access_token: str) -> None:
        self._session = session
        self._token = access_token

    def _mask(self, text: str) -> str:
        """Затирает токен в любой строке перед логированием."""
        if self._token and self._token in text:
            return text.replace(self._token, "***")
        return text

    def _log_request(self, path: str, params: dict[str, Any] | None) -> None:
        """Логирует полный URL запроса с параметрами (токен замаскирован)."""
        from urllib.parse import urlencode
        query = f"?{urlencode(params)}" if params else ""
        _LOGGER.debug("API → GET %s%s", path, query)

    async def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        plain_ok: bool = False,
    ) -> Any:
        url = f"{API_BASE_URL}{path}"
        self._log_request(path, params)
        try:
            async with self._session.get(
                url,
                params=params,
                headers={"Access-Token": self._token},
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status == 401:
                    raise DnevnikAuthError("Токен недействителен (401)")
                if resp.status == 429:
                    raise DnevnikRateLimitError("Слишком много запросов (429)")
                resp.raise_for_status()
                if plain_ok:
                    data = _decode_json_or_text(await resp.read())
                else:
                    data = await resp.json(content_type=None)
                if isinstance(data, list):
                    shape = f"список из {len(data)} эл."
                elif isinstance(data, dict):
                    shape = f"словарь, ключи: {sorted(data.keys())[:10]}"
                else:
                    shape = type(data).__name__
                _LOGGER.debug("API ← %s %s: %s", resp.status, path, shape)
                return data
        except DnevnikApiError:
            raise
        except (TimeoutError, aiohttp.ClientError) as err:
            raise DnevnikApiError(
                self._mask(f"Сетевая ошибка при запросе {url}: {err}")
            ) from err

    async def users_me(self) -> Any:
        return await self._get("/users/me")

    async def schools(self) -> Any:
        return await self._get("/schools")

    async def marks_range(
        self, person_id: str, school_id: str, date_from: str, date_to: str
    ) -> Any:
        return await self._get(
            f"/persons/{person_id}/schools/{school_id}/marks/{date_from}/{date_to}"
        )

    async def marks_by_lesson_date(self, person_id: str, date: str) -> Any:
        return await self._get(f"/lessons/{date}/persons/{person_id}/marks")

    async def homeworks(
        self, person_id: str, school_id: str, date_from: str, date_to: str
    ) -> Any:
        return await self._get(
            f"/persons/{person_id}/school/{school_id}/homeworks",
            params={"startDate": date_from, "endDate": date_to},
        )

    async def person_edu_groups(self, person_id: str) -> Any:
        """Учебные группы (классы) персоны."""
        return await self._get(f"/persons/{person_id}/edu-groups")

    async def schedules(
        self, person_id: str, group_id: int, date_from: str, date_to: str
    ) -> Any:
        """Расписание класса на даты. В путь — id класса, не предметной подгруппы."""
        return await self._get(
            f"/persons/{person_id}/groups/{group_id}/schedules",
            params={"startDate": date_from, "endDate": date_to},
        )

    async def reporting_periods(self, group_id: int) -> Any:
        """Отчётные периоды (четверти) учебной группы."""
        return await self._get(f"/edu-groups/{group_id}/reporting-periods")

    async def group_subjects(self, group_id: int) -> Any:
        """Предметы класса в текущем отчётном периоде. Оценок других учеников тут нет."""
        return await self._get(f"/edu-groups/{group_id}/subjects")

    async def subject_avg_mark(self, person_id: str, period_id: str, subject_id: str) -> Any:
        """Средний балл персоны по одному предмету. Ответ — текст вроде «4,67»."""
        return await self._get(
            f"/persons/{person_id}/reporting-periods/{period_id}/subjects/{subject_id}/avg-mark",
            plain_ok=True,
        )

    async def all_final_marks(self, person_id: str, group_id: int) -> Any:
        """Итоговые оценки персоны в учебной группе по всем периодам."""
        return await self._get(
            f"/persons/{person_id}/edu-groups/{group_id}/allfinalmarks"
        )


# ---------- сборка «снимка» ----------


def _as_list(data: Any) -> list[dict[str, Any]]:
    """Приводит ответ API к списку словарей; ошибки и пустоту — в []."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    return []


def _school_id_of(group: dict[str, Any]) -> str:
    """Id школы группы. В живом ответе поле называется schoolID."""
    school = group.get("schoolId")
    if school is None:
        school = group.get("schoolID")
    if school is None and isinstance(group.get("school"), dict):
        school = group["school"].get("id")
    return str(school) if school is not None else ""


def _pick_class_group(
    groups: list[dict[str, Any]], school_id: str
) -> dict[str, Any] | None:
    """Класс персоны в этой школе: type Group без родителя, самый свежий год.

    В путь расписания подставляется id класса. Предметная подгруппа
    (type Subgroup, parentIds заполнен) отдаёт не все уроки.
    """
    classes: list[tuple[int, dict[str, Any]]] = []
    for group in groups:
        if _school_id_of(group) != str(school_id) or group.get("id") is None:
            continue
        kind = str(group.get("type") or "").lower()
        parents = group.get("parentIds")
        if kind == "subgroup" or (isinstance(parents, list) and parents):
            continue
        if kind not in ("group", "class"):
            continue
        try:
            year = int(group.get("studyyear") or 0)
        except (TypeError, ValueError):
            year = 0
        classes.append((year, group))
    if not classes:
        return None
    classes.sort(key=lambda item: item[0], reverse=True)
    return classes[0][1]


def _lesson_hours(hours: Any) -> tuple[str | None, str | None, str | None]:
    """Строка времени урока и границы, если формат «ЧЧ:ММ - ЧЧ:ММ»."""
    if not isinstance(hours, str):
        return None, None, None
    raw = hours.strip()
    if not raw:
        return None, None, None
    if " - " not in raw:
        return raw, None, None
    start, end = (part.strip() for part in raw.split(" - ", 1))
    if not start or not end:
        return raw, None, None
    return raw, start, end


def _subjects_by_id(items: Any) -> dict[Any, str]:
    names: dict[Any, str] = {}
    for subject in _as_list(items):
        if subject.get("id") is not None:
            names[subject["id"]] = subject.get("name") or "?"
    return names


def _teachers_by_id(items: Any) -> dict[Any, str]:
    """Имена учителей. В расписании id лежит в person, в ДЗ — прямо в элементе."""
    names: dict[Any, str] = {}
    for teacher in _as_list(items):
        person = teacher.get("person") if isinstance(teacher.get("person"), dict) else None
        if person is not None and person.get("id") is not None:
            names[person["id"]] = person.get("shortName") or person.get("name") or "?"
            continue
        if teacher.get("id") is not None:
            names[teacher["id"]] = teacher.get("shortName") or teacher.get("name") or "?"
    return names


def _schedule_week(sched_raw: Any, today_str: str) -> dict[str, list[dict[str, Any]]]:
    """Уроки по дням из ответа /schedules, начиная с сегодня.

    title урока — тема, не предмет. Имя предмета берётся из subjects того же дня.
    """
    data = sched_raw if isinstance(sched_raw, dict) else {}
    by_day: dict[str, list[dict[str, Any]]] = {}
    for day in _as_list(data.get("days")):
        day_date = str(day.get("date") or "")[:10]
        if not day_date or day_date < today_str:
            continue
        subjects = _subjects_by_id(day.get("subjects"))
        teachers = _teachers_by_id(day.get("teachers"))
        views: list[dict[str, Any]] = []
        for lesson in _as_list(day.get("lessons")):
            teacher_names = [
                teachers.get(teacher_id)
                for teacher_id in (lesson.get("teachers") or [])
            ]
            hours, time_start, time_end = _lesson_hours(lesson.get("hours"))
            views.append(
                {
                    "number": lesson.get("number"),
                    "subject": subjects.get(lesson.get("subjectId"), "?"),
                    "theme": lesson.get("title"),
                    "teacher": ", ".join(
                        name for name in teacher_names if name and name != "?"
                    )
                    or None,
                    "hours": hours,
                    "time_start": time_start,
                    "time_end": time_end,
                }
            )
        if views:
            by_day[day_date] = sorted(views, key=lambda item: item.get("number") or 0)
    return dict(sorted(by_day.items()))

def _parse_utc(value: str | None, tz: ZoneInfo) -> datetime | None:
    """Парсит время API (без зоны — это UTC) и переводит в локальную зону."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(tz)


def _stored_mark_value(mark: dict[str, Any]) -> str:
    """Значение оценки в том виде, в каком его сравниваем между циклами."""
    value = mark.get("value")
    return "" if value is None else str(value)


def _homework_by_id(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Задания недели по id работы. Одно и то же задание не берём дважды."""
    week = snapshot.get("homework_week") or {}
    by_id: dict[str, dict[str, Any]] = {}
    if not isinstance(week, dict):
        return by_id
    for day in sorted(week):
        day_tasks = week[day]
        if not isinstance(day_tasks, list):
            continue
        for task in day_tasks:
            if not isinstance(task, dict):
                continue
            raw_id = task.get("id")
            if raw_id is None or str(raw_id) == "":
                continue
            by_id[str(raw_id)] = task
    return by_id


def _homework_event(task: dict[str, Any]) -> dict[str, Any]:
    """Поля события о новом домашнем задании."""
    return {
        "id": str(task.get("id")),
        "subject": task.get("subject"),
        "text": task.get("text"),
        "lesson_date": task.get("lesson_date"),
    }


def _avg(values: list[Any]) -> float | None:
    clean = [float(v) for v in values if isinstance(v, (int, float))]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 2)


def _mark_value_int(mark: dict[str, Any]) -> int | None:
    try:
        return int(str(mark.get("value", "")).strip())
    except (TypeError, ValueError):
        return None


def _mark_view(
    mark: dict[str, Any],
    lessons_by_id: dict[int, dict[str, Any]],
    subjects_by_id: dict[int, str],
    tz: ZoneInfo,
) -> dict[str, Any]:
    lesson = lessons_by_id.get(mark.get("lesson"))
    set_at = _parse_utc(mark.get("date"), tz)
    return {
        "value": mark.get("value"),
        "mood": MOOD_MAP.get(mark.get("mood"), mark.get("mood")),
        "subject": subjects_by_id.get(lesson.get("subjectId"), "?") if lesson else "?",
        "lesson_date": (lesson.get("date") or "")[:10] if lesson else None,
        "lesson_number": lesson.get("number") if lesson else None,
        "theme": lesson.get("title") if lesson else None,
        "set_at_local": set_at.strftime("%d.%m %H:%M") if set_at else None,
        "id": mark.get("id_str") or mark.get("id"),
    }


def _week_stats(
    marks: list[dict[str, Any]],
    lessons_by_id: dict[int, dict[str, Any]],
    subjects_by_id: dict[int, str],
    tz: ZoneInfo,
) -> dict[str, Any]:
    """Статистика по дате выставления (как в самом дневнике) + список оценок."""
    by_day: dict[str, list[int]] = {}
    by_subject: dict[str, list[int]] = {}
    views: list[dict[str, Any]] = []
    for mark in marks:
        value = _mark_value_int(mark)
        set_at = _parse_utc(mark.get("date"), tz)
        if set_at is None:
            continue
        day = set_at.date().isoformat()
        by_day.setdefault(day, []).append(value if value is not None else 0)
        lesson = lessons_by_id.get(mark.get("lesson"))
        subject: str = "?"
        if lesson is not None:
            subject = subjects_by_id.get(lesson.get("subjectId"), "?")
            by_subject.setdefault(subject, []).append(value if value is not None else 0)
        views.append(
            {
                "value": mark.get("value"),
                "mood": MOOD_MAP.get(mark.get("mood"), mark.get("mood")),
                "subject": subject,
                "theme": lesson.get("title") if lesson else None,
                "set_at_local": set_at.strftime("%d.%m %H:%M"),
                "set_at_iso": mark.get("date") or "",
                "id": mark.get("id_str") or mark.get("id"),
            }
        )
    views.sort(key=lambda v: v["set_at_iso"])
    flat = [v for values in by_day.values() for v in values]
    return {
        "count": len(marks),
        "avg": _avg(flat),
        "by_day": {d: _avg(v) for d, v in sorted(by_day.items())},
        "by_subject": {
            s: {"count": len(v), "avg": _avg(v)}
            for s, v in sorted(by_subject.items())
        },
        "marks": views,
        "note": "по дате выставления",
    }


def _current_period(
    periods: list[dict[str, Any]], today_iso: str,
) -> dict[str, Any] | None:
    """Отчётный период, в который попадает сегодня."""
    for period in periods:
        start = (period.get("start") or "")[:10]
        finish = (period.get("finish") or "")[:10]
        if start and finish and start <= today_iso <= finish:
            return period
    return None


def _period_id(period: dict[str, Any] | None) -> str | None:
    """id периода для пути avg-mark. В ответе периодов это id, не number."""
    if not period or period.get("id") is None:
        return None
    return str(period.get("id_str") or period.get("id"))


def _empty_period_avg() -> dict[str, Any]:
    return {"period": None, "by_subject": {}, "fetched_at": None}


def _decode_json_or_text(payload: bytes) -> Any:
    """JSON, а если тело не JSON — текст как есть.

    Средний балл предмета приходит текстом «4,67»: для JSON это число 4 и лишняя запятая.
    """
    try:
        return json.loads(payload)
    except ValueError:
        return payload.decode("utf-8", errors="replace").strip()


def _plain_avg_text(raw: Any) -> str | None:
    """Число дневника как текст. Пустой и нечисловой ответ пропускаем."""
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        text = str(raw)
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        return None
    if _PLAIN_AVG.fullmatch(text):
        return text
    return None


def _build_final_marks(
    finals_raw: Any,
    periods: list[dict[str, Any]],
    subjects_by_id: dict[int, str],
    today_iso: str,
    edu_group_name: str,
) -> dict[str, Any]:
    """Итоговые оценки по четвертям. Формат сверен на живом API:
    {"marks": [...], "works": [...], "subjects": [...], "workTypes": [...]}."""

    data = finals_raw if isinstance(finals_raw, dict) else {}
    api_subjects: dict[Any, str] = {}
    for s in _as_list(data.get("subjects")):
        if s.get("id") is not None:
            api_subjects[s.get("id")] = s.get("name") or "?"

    def subject_name(sid: Any) -> str:
        if sid in api_subjects:
            return api_subjects[sid]
        return subjects_by_id.get(sid, "?")

    works_by_id: dict[Any, dict[str, Any]] = {}
    for w in _as_list(data.get("works")):
        if w.get("id") is not None:
            works_by_id[w.get("id")] = w

    def period_key(period_type: Any, period_number: Any) -> str:
        if str(period_type or "").lower() != "quarter":
            return "Год"
        for p in periods:
            if p.get("number") == period_number:
                return p.get("name") or f"Четверть {(period_number or 0) + 1}"
        return f"Четверть {(period_number if isinstance(period_number, int) else 0) + 1}"

    by_period: dict[str, dict[str, list[str]]] = {}
    for m in _as_list(data.get("marks")):
        work = works_by_id.get(m.get("work"))
        if work is None:
            continue
        key = period_key(work.get("periodType"), work.get("periodNumber"))
        by_period.setdefault(key, {}).setdefault(
            subject_name(work.get("subjectId")), []
        ).append(str(m.get("textValue") or m.get("value") or "?"))

    result: dict[str, dict[str, str]] = {}
    for p in sorted(periods, key=lambda x: x.get("start") or ""):
        name = p.get("name") or ""
        if name in by_period:
            result[name] = {
                s: ", ".join(v) for s, v in sorted(by_period.pop(name).items())
            }
    for name, subj_map in by_period.items():  # «Год» и прочее — в конце
        result[name] = {s: ", ".join(v) for s, v in sorted(subj_map.items())}

    current_period = _current_period(periods, today_iso)
    current = current_period.get("name") if current_period else None
    return {
        "edu_group": edu_group_name,
        "current_period": current,
        "by_period": result,
    }


class DnevnikCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Один координатор на запись: общий снимок данных."""

    def __init__(
        self,
        hass,
        client: DnevnikClient,
        *,
        entry_id: str,
        person_id: str,
        person_name: str,
        school_id: str,
        school_name: str,
        update_interval_min: int,
        quiet_hours: bool,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"dnevnik_ru_{person_id}",
            update_interval=timedelta(minutes=update_interval_min),
        )
        self.client = client
        self.entry_id = entry_id
        self.person_id = person_id
        self.person_name = person_name
        self.school_id = school_id
        self.school_name = school_name
        self.quiet_hours = quiet_hours
        self._bypass_quiet_hours = False
        self._tz = ZoneInfo(hass.config.time_zone)

        # Персистентный кэш: последний удачный снимок переживает перезапуск HA
        self._store = DnevnikSnapshotStore(hass, entry_id)
        self._cache_loaded = False

        # Виденные оценки (id → значение) и id домашних заданий. Грузим один раз.
        self._seen_store = DnevnikSeenStore(hass, entry_id)
        self._seen: dict[str, Any] | None = None
        self.latest_new_marks: list[dict[str, Any]] = []
        self.latest_changed_marks: list[dict[str, Any]] = []
        self.latest_new_homework: list[dict[str, Any]] = []

        # Кэш учебной группы и периодов: класс меняется раз в год, четверти — раз в четверть
        self._edu_group_id: int | None = None
        self._edu_group_name: str = ""
        self._periods: list[dict[str, Any]] | None = None
        # Средний балл четверти: отдельный редкий запрос, не каждый цикл
        self._period_avg: dict[str, Any] | None = None
        self._period_avg_at: datetime | None = None
        self._period_avg_period_id: str | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """Одно устройство на запись — одинаковое у сенсоров, кнопки и связи."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.entry_id)},
            name=f"Дневник.ру — {self.person_name}",
            manufacturer=MANUFACTURER,
            model="API Дневник.ру",
        )

    async def async_refresh_now(self) -> None:
        """Опрос сразу. Тихие часы кнопку «Обновить данные» не глушат."""
        self._bypass_quiet_hours = True
        try:
            await self.async_refresh()
        finally:
            self._bypass_quiet_hours = False

    async def _fetch(self, label: str, factory):
        """Один запрос с одной повторной попыткой при сетевом сбое.

        API Дневник.ру сбрасывает одновременные соединения, поэтому
        запросы идут строго по очереди. Возвращает ответ либо исключение
        DnevnikApiError (кроме 401 — оно пробрасывается выше).
        """
        try:
            return await factory()
        except DnevnikAuthError:
            raise
        except DnevnikApiError as err:
            _LOGGER.warning("%s: %s — повторяю через 3 сек", label, err)
        await asyncio.sleep(3)
        try:
            return await factory()
        except DnevnikApiError as err:
            _LOGGER.warning("%s: повтор не удался (%s) — беру из прошлого снимка", label, err)
            return err

    async def _async_update_data(self) -> dict[str, Any]:
        now_local = datetime.now(self._tz)
        today = now_local.date()
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)
        this_monday = today - timedelta(days=today.weekday())
        prev_monday = this_monday - timedelta(days=7)

        _LOGGER.debug(
            "Цикл: окно оценок %s..%s, окно ДЗ %s..%s",
            prev_monday, tomorrow, prev_monday, (today + timedelta(days=7)),
        )

        # Свежий кэш: если HA только что перезапускался, отдаём последний удачный
        # снимок без запросов к API, пока не истечёт обычный интервал обновления.
        if not self._cache_loaded:
            self._cache_loaded = True
            cached = await self._store.async_load()
            if isinstance(cached, dict):
                last_sync = _parse_utc(cached.get("last_sync"), self._tz)
                if last_sync is not None and now_local - last_sync < self.update_interval:
                    _LOGGER.info(
                        "Dnevnik.ru: использую кэш от %s (перезапуск, обновление пропущено)",
                        last_sync.strftime("%d.%m %H:%M"),
                    )
                    return cached

        # Тихие часы: пропуск цикла, если данные уже есть
        if (
            self.quiet_hours
            and not self._bypass_quiet_hours
            and self.data is not None
            and QUIET_HOURS_START <= now_local.hour < QUIET_HOURS_END
        ):
            _LOGGER.debug(
                "Тихие часы (%02d:00–%02d:00), цикл пропущен",
                QUIET_HOURS_START, QUIET_HOURS_END,
            )

            return self.data

        # Один цикл — запросы по очереди. Сбой отдельного запроса не роняет
        # цикл: разделы снимка по упавшему запросу берутся из прошлого удачного.
        # Окно оценок: от понедельника прошлой недели до завтра (один запрос покрывает обе недели).
        # Окно ДЗ: от понедельника прошлой недели до +7 дней — чтобы джойн покрыл и вчерашние уроки.
        # Окно расписания: с сегодня до +7 дней. Уроки без домашнего задания
        # в ответе ДЗ не приходят, поэтому расписание — отдельная ручка.
        # Запросы идут по очереди: API Дневник.ру сбрасывает параллельные
        # соединения (Connection reset by peer при одновременном залпе).
        try:
            marks_range_raw = await self._fetch(
                "Оценки за окно",
                lambda: self.client.marks_range(
                    self.person_id,
                    self.school_id,
                    prev_monday.isoformat(),
                    tomorrow.isoformat(),
                ),
            )
            marks_today_raw = await self._fetch(
                "Оценки за сегодня",
                lambda: self.client.marks_by_lesson_date(self.person_id, today.isoformat()),
            )
            marks_yesterday_raw = await self._fetch(
                "Оценки за вчера",
                lambda: self.client.marks_by_lesson_date(self.person_id, yesterday.isoformat()),
            )
            hw_raw = await self._fetch(
                "ДЗ/уроки",
                lambda: self.client.homeworks(
                    self.person_id,
                    self.school_id,
                    prev_monday.isoformat(),
                    (today + timedelta(days=7)).isoformat(),
                ),
            )
        except DnevnikAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err

        prev = self.data if isinstance(self.data, dict) else {}

        # Класс ребёнка — один раз, дальше из кэша. Расписание ходит в id класса.
        if self._edu_group_id is None:
            try:
                groups = _as_list(await self.client.person_edu_groups(self.person_id))
            except DnevnikApiError:
                groups = []
            chosen = _pick_class_group(groups, self.school_id)
            if chosen is not None:
                self._edu_group_id = chosen["id"]
                self._edu_group_name = (
                    chosen.get("name") or chosen.get("fullName") or ""
                )
                _LOGGER.debug(
                    "Класс: id=%s, name=%r (всего групп у персоны: %d)",
                    self._edu_group_id, self._edu_group_name, len(groups),
                )
            else:
                _LOGGER.warning(
                    "Класс в школе %s не найден среди %d групп — расписание пропущено",
                    self.school_id, len(groups),
                )

        if self._edu_group_id is not None:
            group_id = self._edu_group_id
            try:
                sched_raw = await self._fetch(
                    "Расписание",
                    lambda: self.client.schedules(
                        self.person_id,
                        group_id,
                        today.isoformat(),
                        (today + timedelta(days=7)).isoformat(),
                    ),
                )
            except DnevnikAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
        else:
            sched_raw = DnevnikApiError("Класс не найден")

        # Упали все запросы цикла: отдаём прошлый снимок, если он есть.
        # UpdateFailed остаётся только для первого запуска без данных.
        cycle_results = (
            marks_range_raw, marks_today_raw, marks_yesterday_raw, hw_raw, sched_raw,
        )
        if all(isinstance(result, DnevnikApiError) for result in cycle_results):
            if prev:
                _LOGGER.warning(
                    "Все запросы к API не удались, показываю данные от %s",
                    prev.get("last_sync"),
                )
                degraded = dict(prev)
                degraded["degraded"] = True
                return degraded
            raise UpdateFailed("; ".join(str(result) for result in cycle_results))

        # Частичные сбои: помечаем разделы, которые возьмём из прошлого снимка
        stale: list[str] = []
        if isinstance(marks_range_raw, DnevnikApiError):
            _LOGGER.warning("Оценки за окно: %s — беру из прошлого снимка", marks_range_raw)
            stale += ["marks_week", "marks_prev_week"]
            marks_range_raw = None
        if isinstance(marks_today_raw, DnevnikApiError):
            _LOGGER.warning("Оценки за сегодня: %s — беру из прошлого снимка", marks_today_raw)
            stale.append("marks_today")
            marks_today_raw = None
        if isinstance(marks_yesterday_raw, DnevnikApiError):
            _LOGGER.warning("Оценки за вчера: %s — беру из прошлого снимка", marks_yesterday_raw)
            stale.append("marks_yesterday")
            marks_yesterday_raw = None
        if isinstance(hw_raw, DnevnikApiError):
            _LOGGER.warning("ДЗ: %s — беру из прошлого снимка", hw_raw)
            stale += ["lessons_by_day", "homework_week", "homework_next"]
            hw_raw = None
        if isinstance(sched_raw, DnevnikApiError):
            _LOGGER.warning("Расписание: %s — беру из прошлого снимка", sched_raw)
            stale.append("schedule_week")
            sched_raw = None

        hw_dict = hw_raw if isinstance(hw_raw, dict) else {}
        sched_dict = sched_raw if isinstance(sched_raw, dict) else {}
        _LOGGER.debug(
            "Ответы API: marks_range=%d, today=%d, yesterday=%d; "
            "ДЗ: works=%d, lessons=%d, subjects=%d; расписание: дней=%d",
            len(_as_list(marks_range_raw)),
            len(_as_list(marks_today_raw)),
            len(_as_list(marks_yesterday_raw)),
            len(_as_list(hw_dict.get("works"))),
            len(_as_list(hw_dict.get("lessons"))),
            len(_as_list(hw_dict.get("subjects"))),
            len(_as_list(sched_dict.get("days"))),
        )

        # Четверти — раз в срок жизни интеграции; итоговые оценки — каждый цикл.
        # Сбой итоговых не роняет весь цикл: деградация, а не падение.
        finals_raw = None
        if self._edu_group_id is not None:
            if self._periods is None:
                try:
                    self._periods = _as_list(
                        await self.client.reporting_periods(self._edu_group_id)
                    )
                except DnevnikApiError:
                    self._periods = []
            try:
                finals_raw = await self.client.all_final_marks(
                    self.person_id, self._edu_group_id
                )
            except DnevnikApiError as err:
                _LOGGER.warning("Не удалось получить итоговые оценки: %s", err)

        await self._refresh_period_avg(now_local, today.isoformat(), prev)

        snapshot = self._build_snapshot(
            now_local,
            marks_range_raw,
            marks_today_raw,
            marks_yesterday_raw,
            hw_raw,
            self._periods or [],
            finals_raw,
            self._edu_group_name,
            self._tz,
            sched_raw,
        )

        if stale:
            for key in stale:
                if key in prev:
                    snapshot[key] = prev[key]
            # last_sync не двигаем: честно показываем время прошлой полной синхронизации
            if prev.get("last_sync"):
                snapshot["last_sync"] = prev["last_sync"]
            snapshot["degraded"] = True
            snapshot["stale_sections"] = stale
            _LOGGER.warning("Цикл деградировал, устаревшие разделы: %s", ", ".join(stale))
        else:
            snapshot["degraded"] = False

        snapshot["period_avg"] = self._period_avg or _empty_period_avg()

        await self._store.async_save(snapshot)

        # Объявления — уже после сохранения кэша, чтобы в кэше не остался
        # устаревший список «новых» и «изменённых».
        await self._announce_updates(snapshot, stale)
        return snapshot

    def _keep_period_avg(self, now_local: datetime, period_id: str, prev: dict[str, Any]) -> None:
        """Сбой не затирает прошлый балл и не повторяется каждые 15 минут."""
        self._period_avg_at = now_local
        self._period_avg_period_id = period_id
        if self._period_avg is None and isinstance(prev.get("period_avg"), dict):
            self._period_avg = prev["period_avg"]

    async def _refresh_period_avg(
        self, now_local: datetime, today_iso: str, prev: dict[str, Any],
    ) -> None:
        """Средний балл четверти по каждому предмету. Не каждый цикл.

        Общая ручка без предмета отдаёт одно число на все предметы сразу,
        поэтому по предметам ходим отдельно и строго по очереди.
        Кнопка «Обновить данные» запрашивает сразу. Сбой не помечает весь цикл устаревшим.
        """
        period = _current_period(self._periods or [], today_iso)
        period_id = _period_id(period)
        if period_id is None or self._edu_group_id is None:
            if self._period_avg is None and isinstance(prev.get("period_avg"), dict):
                self._period_avg = prev["period_avg"]
            return

        fresh = (
            self._period_avg_at is not None
            and self._period_avg_period_id == period_id
            and now_local - self._period_avg_at < timedelta(hours=PERIOD_AVG_REFRESH_HOURS)
        )
        if fresh and not self._bypass_quiet_hours:
            return

        group_id = self._edu_group_id
        try:
            subjects_raw = await self._fetch(
                "Предметы класса",
                lambda: self.client.group_subjects(group_id),
            )
        except DnevnikAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        if isinstance(subjects_raw, DnevnikApiError):
            self._keep_period_avg(now_local, period_id, prev)
            return

        subjects: list[tuple[str, str]] = []
        for item in _as_list(subjects_raw):
            if item.get("id") is None:
                continue
            subject_id = str(item.get("id_str") or item.get("id"))
            subjects.append((subject_id, item.get("name") or subject_id))

        by_subject: dict[str, str] = {}
        errors = 0
        for subject_id, name in subjects:
            try:
                raw = await self._fetch(
                    "Средний балл по предмету",
                    lambda subject_id=subject_id: self.client.subject_avg_mark(
                        self.person_id, period_id, subject_id,
                    ),
                )
            except DnevnikAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            if isinstance(raw, DnevnikApiError):
                errors += 1
                continue
            value = _plain_avg_text(raw)
            if value:
                by_subject[name] = value

        if subjects and errors == len(subjects):
            _LOGGER.warning(
                "Средний балл четверти: не удалось ни по одному предмету (%d)", len(subjects),
            )
            self._keep_period_avg(now_local, period_id, prev)
            return

        self._period_avg = {
            "period": period.get("name") if period else None,
            "by_subject": dict(sorted(by_subject.items())),
            "fetched_at": now_local.isoformat(),
        }
        self._period_avg_at = now_local
        self._period_avg_period_id = period_id
        _LOGGER.debug(
            "Средний балл четверти: период=%s, предметов=%d, ошибок=%d",
            self._period_avg["period"], len(by_subject), errors,
        )

    async def _announce_updates(
        self, snapshot: dict[str, Any], stale: list[str],
    ) -> None:
        """Сравнивает снимок с виденными и шлёт события.

        Устаревший раздел не смотрим: в нём прошлая копия, по ней нельзя
        решать, что оценка или задание новые. Первый удачный опрос раздела
        только запоминает текущее и молчит.
        """
        if self._seen is None:
            self._seen = await self._seen_store.async_load()
        state = self._seen
        dirty = False

        marks_stale = "marks_week" in stale or "marks_prev_week" in stale
        if marks_stale:
            new_marks: list[dict[str, Any]] = []
            changed: list[dict[str, Any]] = []
        else:
            new_marks, changed, marks_dirty = self._collect_mark_updates(snapshot, state)
            dirty = dirty or marks_dirty

        homework_stale = "homework_week" in stale
        if homework_stale:
            new_homework: list[dict[str, Any]] = []
        else:
            new_homework, homework_dirty = self._collect_homework_updates(snapshot, state)
            dirty = dirty or homework_dirty

        _LOGGER.debug(
            "Обнаружение: новых оценок=%d, изменённых=%d, новых ДЗ=%d, "
            "marks_ready=%s, homework_ready=%s",
            len(new_marks), len(changed), len(new_homework),
            state["marks_ready"], state["homework_ready"],
        )

        if dirty:
            await self._seen_store.async_save(state)

        snapshot["new_marks"] = new_marks
        snapshot["changed_marks"] = changed
        snapshot["new_homework"] = new_homework
        self.latest_new_marks = new_marks
        self.latest_changed_marks = changed
        self.latest_new_homework = new_homework

        child = self.person_name
        if new_marks:
            self.hass.bus.async_fire(
                "dnevnik_ru_new_marks",
                {"child": child, "marks": new_marks},
            )
            _LOGGER.info(
                "Dnevnik.ru: новые оценки (%d): %s",
                len(new_marks),
                ", ".join(f"{m['subject']}: {m['value']}" for m in new_marks),
            )
        if changed:
            self.hass.bus.async_fire(
                "dnevnik_ru_changed_marks",
                {"child": child, "marks": changed},
            )
            _LOGGER.info(
                "Dnevnik.ru: изменённые оценки (%d): %s",
                len(changed),
                ", ".join(
                    f"{m['subject']}: {m['previous_value']} → {m['value']}" for m in changed
                ),
            )
        if new_homework:
            self.hass.bus.async_fire(
                "dnevnik_ru_new_homework",
                {"child": child, "homeworks": new_homework},
            )
            _LOGGER.info(
                "Dnevnik.ru: новое домашнее задание (%d): %s",
                len(new_homework),
                ", ".join(item["subject"] for item in new_homework),
            )

    def _collect_mark_updates(
        self, snapshot: dict[str, Any], state: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        """Новые id и сменившееся значение. Первый опрос только заполняет пары."""
        by_id: dict[str, dict[str, Any]] = {}
        for mark in (
            list(snapshot["marks_week"].get("marks", []))
            + list(snapshot["marks_prev_week"].get("marks", []))
        ):
            if mark.get("id") is None:
                continue
            by_id[str(mark["id"])] = mark

        known: dict[str, str | None] = state["marks"]
        new: list[dict[str, Any]] = []
        changed: list[dict[str, Any]] = []
        dirty = False

        if not state["marks_ready"]:
            state["marks_ready"] = True
            dirty = True
        else:
            for mid, mark in by_id.items():
                value = _stored_mark_value(mark)
                if mid not in known:
                    new.append(mark)
                    continue
                previous = known[mid]
                if previous is not None and previous != value:
                    changed.append({**mark, "previous_value": previous})
            new.sort(key=lambda mark: mark.get("set_at_iso") or "")
            changed.sort(key=lambda mark: mark.get("set_at_iso") or "")

        for mid, mark in by_id.items():
            value = _stored_mark_value(mark)
            if known.get(mid) != value:
                known[mid] = value
                dirty = True
        if new or changed:
            dirty = True
        return new, changed, dirty

    def _collect_homework_updates(
        self, snapshot: dict[str, Any], state: dict[str, Any],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Новые id работ. Первый опрос запоминает текущие задания и молчит."""
        by_id = _homework_by_id(snapshot)
        known: set[str] = state["homework"]
        new: list[dict[str, Any]] = []
        dirty = False

        if not state["homework_ready"]:
            state["homework_ready"] = True
            dirty = True
        else:
            for work_id, task in by_id.items():
                if work_id not in known:
                    new.append(_homework_event(task))
            new.sort(key=lambda item: (item.get("lesson_date") or "", item.get("subject") or ""))

        before = len(known)
        known.update(by_id)
        if len(known) != before or new:
            dirty = True
        return new, dirty

    def _build_snapshot(
        self,
        now_local: datetime,
        marks_range_raw: Any,
        marks_today_raw: Any,
        marks_yesterday_raw: Any,
        hw_raw: Any,
        periods: list[dict[str, Any]],
        finals_raw: Any,
        edu_group_name: str,
        tz: ZoneInfo,
        sched_raw: Any = None,
    ) -> dict[str, Any]:
        today = now_local.date()
        today_str = today.isoformat()
        yesterday_str = (today - timedelta(days=1)).isoformat()
        tomorrow_str = (today + timedelta(days=1)).isoformat()
        this_monday = today - timedelta(days=today.weekday())
        prev_monday = this_monday - timedelta(days=7)

        def _next_school_day(from_date: date) -> date:
            d = from_date + timedelta(days=1)
            while d.weekday() >= 5:  # 5 — суббота, 6 — воскресенье
                d += timedelta(days=1)
            return d

        next_school_day = _next_school_day(today)
        next_school_day_str = next_school_day.isoformat()

        # --- джойны из ответа ДЗ: предметы, учителя, уроки ---
        subjects_by_id: dict[int, str] = {}
        teachers_by_id: dict[int, str] = {}
        lessons_by_id: dict[int, dict[str, Any]] = {}
        lessons_by_day: dict[str, list[dict[str, Any]]] = {}
        hw_by_day: dict[str, list[dict[str, Any]]] = {}

        hw = hw_raw if isinstance(hw_raw, dict) else {}
        for s in _as_list(hw.get("subjects")):
            if s.get("id") is not None:
                subjects_by_id[s["id"]] = s.get("name") or "?"
        for t in _as_list(hw.get("teachers")):
            if t.get("id") is not None:
                teachers_by_id[t["id"]] = t.get("shortName") or t.get("name") or "?"
        for lesson in _as_list(hw.get("lessons")):
            lid = lesson.get("id")
            if lid is None:
                continue
            lesson_date = (lesson.get("date") or "")[:10]
            teachers = [teachers_by_id.get(tid, "?") for tid in (lesson.get("teachers") or [])]
            view = {
                "number": lesson.get("number"),
                "subject": subjects_by_id.get(lesson.get("subjectId"), "?"),
                "theme": lesson.get("title"),
                "teacher": ", ".join(x for x in teachers if x and x != "?") or None,
            }
            lessons_by_id[lid] = {
                "subjectId": lesson.get("subjectId"),
                "date": lesson_date,
                "number": lesson.get("number"),
                "title": lesson.get("title"),
            }
            if lesson_date:
                lessons_by_day.setdefault(lesson_date, []).append(view)

        # --- ДЗ: фильтр заглушек, вложения, группировка по дате ---
        for work in _as_list(hw.get("works")):
            text = (work.get("text") or "").strip()
            if text in EMPTY_HW_TEXTS:
                continue
            lesson = lessons_by_id.get(work.get("lesson"))
            files: list[dict[str, Any]] = []
            files_raw = work.get("files")
            for f in (files_raw if isinstance(files_raw, list) else []):
                if isinstance(f, dict):
                    files.append(
                        {
                            "name": f.get("name") or f.get("fileName") or "?",
                            "file_id": f.get("id") or f.get("fileId"),
                        }
                    )
                elif isinstance(f, str):
                    files.append({"name": f, "file_id": None})
                elif isinstance(f, int):
                    files.append({"name": f"вложение {f}", "file_id": f})
                

            raw_id = work.get("id")
            lesson_date = None
            if lesson:
                lesson_date = (lesson.get("date") or "")[:10] or None
            task = {
                "id": None if raw_id is None else str(raw_id),
                "subject": subjects_by_id.get(lesson.get("subjectId"), "?") if lesson else "?",
                "text": text,
                "lesson_date": lesson_date,
                "theme": lesson.get("title") if lesson else None,
                "files": files,
                "has_files": bool(files),
            }
            due = (
                work.get("endDate")
                or work.get("dueDate")
                or (lesson.get("date") if lesson else "")
                or ""
            )
            due = str(due)[:10] or "?"
            hw_by_day.setdefault(due, []).append(task)

        # --- оценки ---
        all_range = _as_list(marks_range_raw)
        current_week: list[dict[str, Any]] = []
        prev_week: list[dict[str, Any]] = []
        for mark in all_range:
            set_at = _parse_utc(mark.get("date"), tz)
            if set_at is None:
                continue
            d = set_at.date()
            if d >= this_monday:
                current_week.append(mark)
            elif d >= prev_monday:
                prev_week.append(mark)

        marks_today = [
            _mark_view(m, lessons_by_id, subjects_by_id, tz)
            for m in _as_list(marks_today_raw)
        ]
        marks_yesterday = [
            _mark_view(m, lessons_by_id, subjects_by_id, tz)
            for m in _as_list(marks_yesterday_raw)
        ]

        return {
            "dates": {
                "today": today_str,
                "yesterday": yesterday_str,
                "tomorrow": tomorrow_str,
                "week_start": this_monday.isoformat(),
                "week_end": (this_monday + timedelta(days=6)).isoformat(),
                "prev_monday": prev_monday.isoformat(),
                "next_school_day": next_school_day_str,
            },
            "marks_today": marks_today,
            "marks_yesterday": marks_yesterday,
            "marks_week": _week_stats(current_week, lessons_by_id, subjects_by_id, tz),
            "marks_prev_week": _week_stats(prev_week, lessons_by_id, subjects_by_id, tz),
            "lessons_by_day": {
                d: sorted(v, key=lambda x: x.get("number") or 0)
                for d, v in sorted(lessons_by_day.items())
            },
            "homework_week": {
                d: v for d, v in sorted(hw_by_day.items()) if d >= today_str
            },
            "final_marks": _build_final_marks(
                finals_raw, periods, subjects_by_id, today_str, edu_group_name
            ),
            "edu_group": edu_group_name,
            "last_sync": now_local.isoformat(),
            "homework_next": hw_by_day.get(next_school_day_str, []),
            "schedule_week": _schedule_week(sched_raw, today_str),
        }

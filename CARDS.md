# Карточки Lovelace

Шесть markdown-карточек: оценки за сегодня и вчера, неделя, средний балл четверти, домашка, расписание, итоги четвертей.
Скриншоты сняты с живого дневника. YAML рядом — тот, которым эти карточки собраны.

Вернуться к обзору: [README.md](README.md). Уведомления о новых оценках: [AUTOMATIONS.md](AUTOMATIONS.md).

Во всех примерах сенсоры называются `sensor.dnevnik_ru_ivan_p_...`.
Замените `ivan_p` на часть имени своего ребёнка. Точные id смотрите в
Настройки → Устройства и службы → ваша запись Dnevnik.ru.

Блок `card_mod` внизу каждой карточки задаёт фон и скругление. Для него нужна
карточка [card-mod](https://github.com/thomasloven/lovelace-card-mod).
Если её нет, вставьте YAML без секции `card_mod` — текст оценок от этого не изменится.

Исходники лежат в `.images/` под теми же именами, что и картинки.

## Оценки за сегодня и вчера

<img src=".images/marks_current.png" alt="Карточка оценок за сегодня и вчера" width="420">

Сенсоры: «Оценки за сегодня» и «Оценки за вчера». Цвет кружка — по числу: 5 зелёный,
4 синий, 3 оранжевый, ниже красный, нечисловая отметка белая.

```yaml
type: markdown
title: 📚 Оценки
content: >
  {% set today = state_attr('sensor.dnevnik_ru_ivan_p_otsenki_za_segodnia',
  'marks') or [] %}

  {% set yest = state_attr('sensor.dnevnik_ru_ivan_p_otsenki_za_vchera',
  'marks') or [] %}

  {% macro m(v) %}{% if v|int == 5 %}🟢{% elif v|int == 4 %}🔵{% elif v|int == 3
  %}🟠{% elif v|int > 0 %}🔴{% else %}⚪️{% endif %}{% endmacro %}


  **Сегодня**{% if not today %} — оценок нет{% endif %}


  {% for mark in today -%}

  {{ m(mark.value) }} {{ mark.subject }} — **{{ mark.value }}**{% if mark.theme
  %} — {{ mark.theme }}{% endif %}

  {% endfor %}


  **Вчера**{% if not yest %} — оценок нет{% endif %}


  {% for mark in yest -%}

  {{ m(mark.value) }} {{ mark.subject }} — **{{ mark.value }}**{% if mark.theme
  %} — {{ mark.theme }}{% endif %}

  {% endfor %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(38,44,58,0.95), rgba(30,36,50,0.95));
    }
```

## Неделя

<img src=".images/week_data.png" alt="Карточка оценок за текущую и прошлую неделю" width="420">

Текущая неделя — списком, с датой и темой. Если по предмету больше одной числовой оценки,
ниже считается свой средний. Прошлая неделя свёрнута по предметам.
Нечисловые отметки в этот средний не входят (сенсор «Оценки за неделю» считает их как ноль —
это другое число, см. [README](README.md#сущности)).

```yaml
type: markdown
title: 📊 Неделя
content: >
  {% set e = 'sensor.dnevnik_ru_ivan_p_otsenki_za_nedeliu' %}

  {% set marks = state_attr(e, 'marks') or [] %}

  {% set prev =
  state_attr('sensor.dnevnik_ru_ivan_p_otsenki_za_proshluiu_nedeliu', 'marks')
  or [] %}

  {% set months = {1:'января', 2:'февраля', 3:'марта', 4:'апреля', 5:'мая',
  6:'июня', 7:'июля', 8:'августа', 9:'сентября', 10:'октября', 11:'ноября',
  12:'декабря'} %}

  {% macro dt(mark) %}{{ mark.set_at_local[:2] | int }} {{
  months[mark.set_at_local[3:5] | int] }}{% endmacro %}

  {% macro m(v) %}{% if v|int == 5 %}🟢{% elif v|int == 4 %}🔵{% elif v|int == 3
  %}🟠{% elif v|int > 0 %}🔴{% else %}⚪️{% endif %}{% endmacro %}

  {% macro line(mark, with_date) %}{{ m(mark.value) }} {{ mark.subject }} — **{{
  mark.value }}**{% if with_date %} · {{ dt(mark) }}{% endif %}{% if mark.theme
  %} — {{ mark.theme }}{% endif %}{% endmacro %}


  **Текущая неделя**


  {% if marks | length == 1 %}

  {{ line(marks[0], false) }}

  {% elif marks %}

  {% for mark in marks -%}

  {{ line(mark, true) }}

  {% endfor %}


  {% set shown = [] %}

  {% for subject, group in marks | groupby('subject') %}

  {% set nums = group | selectattr('value', 'match', '^[0-9]+$') |
  map(attribute='value') | map('int') | list %}

  {% if nums | length > 1 %}{{ m(nums[0]) }} {{ subject }} — средний **{{ nums |
  average | round(2) }}** ({{ nums | length }} оценки)

  {% endif %}

  {% endfor %}

  {% else %}

  Оценок пока нет.

  {% endif %}


  **Прошлая неделя**


  {% if prev %}

  {% for subject, group in prev | groupby('subject') %}

  {% set vals = group | map(attribute='value') | list %}

  {% set nums = group | selectattr('value', 'match', '^[0-9]+$') |
  map(attribute='value') | map('int') | list %}

  {{ m(vals[0]) }} {{ subject }} — {% if vals | length == 1 %}**{{ vals[0]
  }}**{% else %}{{ vals | join(', ') }} · средний **{{ nums | average | round(2)
  }}**{% endif %}

  {% endfor %}

  {% else %}

  Оценок нет.

  {% endif %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(28,34,46,0.95), rgba(34,30,42,0.95));
    }
```


## Средний балл

<img src=".images/avg.png" alt="Карточка среднего балла за четверть" width="420">

Сенсор «Средний балл четверти». Это числа дневника за текущую четверть, по каждому предмету,
не пересчёт оценок за неделю. Цвет кружка — по целой части: `4,67` как четвёрка.

```yaml
type: markdown
title: Средний балл
content: >
  {% set e = 'sensor.dnevnik_ru_ivan_p_srednii_ball_chetverti' %}

  {% set quarter = state_attr(e, 'by_subject') or {} %}

  {% set period = state_attr(e, 'period') %}

  {% macro m(v) %}{% set n = (v | string | replace(',', '.') | float(0)) | int
  %}{% if n == 5 %}🟢{% elif n == 4 %}🔵{% elif n == 3 %}🟠{% elif n > 0 %}🔴{%
  else %}⚪️{% endif %}{% endmacro %}


  {% if period %}**{{ period }}**{% endif %}


  {% if quarter %}

  {% for subject, value in quarter.items() %}

  {{ m(value) }} {{ subject }} — **{{ value }}**

  {% endfor %}

  {% else %}

  Дневник пока не отдал средний балл.

  {% endif %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(32,40,48,0.95), rgba(28,34,46,0.95));
    }
```

## Домашка на сегодня и завтра

<img src=".images/homework.png" alt="Карточка домашнего задания на сегодня и завтра" width="420">

Берётся атрибут `by_day` сенсора «Домашка на неделю»: ключ — дата урока `ГГГГ-ММ-ДД`.
Это календарные сегодня и завтра, а не сенсор «Домашка на завтра» (тот смотрит
следующий учебный день и в пятницу показывает понедельник).

```yaml
type: markdown
title: 📝 Домашка
content: >
  {% set by_day = state_attr('sensor.dnevnik_ru_ivan_p_domashka_na_nedeliu',
  'by_day') or {} %}

  {% set months = {1:'января', 2:'февраля', 3:'марта', 4:'апреля', 5:'мая',
  6:'июня', 7:'июля', 8:'августа', 9:'сентября', 10:'октября', 11:'ноября',
  12:'декабря'} %}

  {% set today = now().strftime('%Y-%m-%d') %}

  {% set tomorrow = (now() + timedelta(days=1)).strftime('%Y-%m-%d') %}


  **Сегодня, {{ today[8:10] | int }} {{ months[today[5:7] | int] }}**


  {% set t = by_day.get(today, []) %}

  {% if not t %}

  ДЗ на сегодня нет ✨

  {% else %}

  {% for hw in t -%}

  **{{ hw.subject }}**

  {{ hw.text if hw.text else '— текст в дневнике —' }}

  {% if hw.has_files %}📎 {{ hw.files | map(attribute='name') | join(', ') }}{%
  endif %}


  {% endfor %}

  {% endif %}


  **Завтра, {{ tomorrow[8:10] | int }} {{ months[tomorrow[5:7] | int] }}**


  {% set tm = by_day.get(tomorrow, []) %}

  {% if not tm %}

  ДЗ на завтра нет ✨

  {% else %}

  {% for hw in tm -%}

  **{{ hw.subject }}**

  {{ hw.text if hw.text else '— текст в дневнике —' }}

  {% if hw.has_files %}📎 {{ hw.files | map(attribute='name') | join(', ') }}{%
  endif %}


  {% endfor %}

  {% endif %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(30,40,36,0.95), rgba(28,34,46,0.95));
    }
```

## Расписание

<img src=".images/schedule.png" alt="Карточка расписания на сегодня и следующий учебный день" width="420">

Сенсор «Расписание на неделю». В `by_day` дата урока (`ГГГГ-ММ-ДД`) и список:
номер, время (`hours`, например «14:00 - 14:40») и предмет. Сначала уроки на сегодня.
Второй блок — следующий учебный день из `next_school_day` (в пятницу и на выходных
это понедельник). Заголовок — день недели: «Понедельник», «Вторник» и так далее.
Сенсор карточка находит сама по имени «Расписание на неделю».

```yaml
type: markdown
title: 📅 Расписание
content: >
  {% set found = states.sensor
  | selectattr('attributes.friendly_name', 'defined')
  | selectattr('attributes.friendly_name', 'search', 'Расписание на неделю')
  | map(attribute='entity_id') | list %}

  {% if found | length == 0 %}

  Сенсор «Расписание на неделю» не найден.

  {% else %}

  {% set sensor = found | first %}

  {% set next_day = state_attr(sensor, 'next_school_day') %}

  {% set today = now().strftime('%Y-%m-%d') %}

  {% set wds =
  ['Понедельник','Вторник','Среда','Четверг','Пятница','Суббота','Воскресенье']
  %}

  {% set seen = namespace(today=0, next=0) %}


  **Сегодня**


  {% for day, lessons in state_attr(sensor, 'by_day').items() %}

  {% if (day | string)[:10] == today %}

  {% for l in lessons | sort(attribute='number') %}

  - **{{ l.number }}.** {{ l.hours ~ ' ' if l.hours else '' }}{{ l.subject }}

  {% endfor %}

  {% set seen.today = 1 %}

  {% endif %}

  {% endfor %}

  {% if seen.today == 0 %}

  _Уроков нет_

  {% endif %}


  {% for day, lessons in state_attr(sensor, 'by_day').items() %}

  {% if next_day and (day | string)[:10] == (next_day | string)[:10] %}

  **{{ wds[as_datetime(next_day).weekday()] }}**


  {% for l in lessons | sort(attribute='number') %}

  - **{{ l.number }}.** {{ l.hours ~ ' ' if l.hours else '' }}{{ l.subject }}

  {% endfor %}

  {% set seen.next = 1 %}

  {% endif %}

  {% endfor %}

  {% if seen.next == 0 %}

  _Дальше учебных дней в расписании нет_

  {% endif %}

  {% endif %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(26,36,48,0.95), rgba(30,34,46,0.95));
    }
```

## Итоговые оценки

<img src=".images/marks_result.png" alt="Карточка итоговых оценок по четвертям" width="420">

Сенсор «Итоговые оценки»: класс, текущая четверть и таблица `by_period`.
Строка «Год» скрывается, если кроме неё периодов нет.

```yaml
type: markdown
title: 🏆 Итоговые оценки
content: >
  {% set e = 'sensor.dnevnik_ru_ivan_p_itogovye_otsenki' %}

  {% set fm = state_attr(e, 'by_period') or {} %}

  {% set cur = state_attr(e, 'current_period') %}

  {% set grp = state_attr(e, 'edu_group') %}


  {% if grp %}**{{ grp }}**{% if cur %} · текущая: {{ cur }}{% endif %}{% endif
  %}


  {% for period, subjects in fm.items() %}

  {% if period != 'Год' or fm | length > 1 %}

  **{{ period }}**{% if period == cur %} ⬅️ идёт сейчас{% endif %}


  {% for s, v in subjects.items() %}

  - {{ s }} — **{{ v }}**

  {% endfor %}

  {% endif %}

  {% endfor %}

  {% if not fm %}Данных пока нет — четверть ещё не закрыта.{% endif %}
card_mod:
  style: |
    ha-card {
      border-radius: 16px;
      padding: 8px 16px;
      background: linear-gradient(160deg, rgba(40,34,30,0.95), rgba(30,32,44,0.95));
    }
```

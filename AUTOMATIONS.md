# Автоматизации

Интеграция не шлёт сообщения сама. После удачного опроса она сравнивает
оценки и домашние задания с тем, что уже видела, и кладёт событие на шину
Home Assistant. На событие вешается любая автоматизация.

Событий три:

| Событие | Когда приходит |
|---|---|
| `dnevnik_ru_new_marks` | в дневнике появилась оценка, которой раньше не было |
| `dnevnik_ru_changed_marks` | учитель изменил значение уже известной оценки |
| `dnevnik_ru_new_homework` | появилось новое домашнее задание |

Вернуться к обзору: [README.md](README.md). Карточки дашборда: [CARDS.md](CARDS.md).

## Новая оценка

```yaml
event_type: dnevnik_ru_new_marks
event_data:
  child: Иван П.
  marks:
    - value: '5'
      subject: Математика
      theme: Свойства чисел
      set_at_local: 02.12 10:15
      set_at_iso: '2026-12-02T02:15:00'
      id: '2561695509467195232'
```

`child` — имя из записи интеграции. `marks` — список новых оценок этого цикла.
Поля те же, что в атрибуте `marks` у недельных сенсоров.

При **первом** удачном опросе все текущие оценки запоминаются, и событие не приходит.
Иначе в первый же вечер пришли бы все оценки за две недели. После перезапуска Home Assistant
старые оценки тоже не объявляются снова: на диске лежит id оценки и её значение.

Сенсор «Новые оценки» показывает, сколько оценок пришло в последнем цикле, и на следующем
цикле обнуляется. Для уведомления удобнее событие: в нём есть сами оценки, а не только число.

## Изменённая оценка

Если учитель поправил уже известную оценку — например, пятёрку заменил на четвёрку —
приходит отдельное событие. В список новых оценок эта правка не попадает.

```yaml
event_type: dnevnik_ru_changed_marks
event_data:
  child: Иван П.
  marks:
    - value: '4'
      previous_value: '5'
      subject: Математика
      theme: Свойства чисел
      set_at_local: 02.12 10:15
      set_at_iso: '2026-12-02T02:15:00'
      id: '2561695509467195232'
```

`previous_value` — каким было значение, `value` — каким стало. Остальные поля те же,
что у новой оценки.

Первый опрос только запоминает текущие значения и это событие не шлёт. После обновления
интеграции со старой версии значения ещё не записаны: ближайший опрос их запоминает
и тоже молчит. Со следующего раза правка уже приходит.

```yaml
alias: "Дневник — оценка изменилась"
trigger:
  - platform: event
    event_type: dnevnik_ru_changed_marks
action:
  - action: notify.mobile_app_phone
    data:
      title: "✏️ Оценка изменилась — {{ trigger.event.data.child }}"
      message: >-
        {% for m in trigger.event.data.marks %}
        {{ m.subject }}: {{ m.previous_value }} → {{ m.value }}
        {% endfor %}
mode: single
```

## Новое домашнее задание

Сравнение идёт по id задания. Первый удачный опрос запоминает задания, которые уже
есть, и молчит. Дальше событие приходит только на новое задание. Правка текста
у уже известного задания отдельным событием не приходит.

```yaml
event_type: dnevnik_ru_new_homework
event_data:
  child: Иван П.
  homeworks:
    - id: '88421'
      subject: Математика
      text: параграф 5, упр. 12
      lesson_date: '2026-12-03'
```

`lesson_date` — дата урока, к которому относится задание, в виде `ГГГГ-ММ-ДД`.
Если урок к заданию не привязан, даты не будет.

```yaml
alias: "Дневник — новое домашнее задание"
trigger:
  - platform: event
    event_type: dnevnik_ru_new_homework
action:
  - action: notify.mobile_app_phone
    data:
      title: "📘 Домашнее задание — {{ trigger.event.data.child }}"
      message: >-
        {% for hw in trigger.event.data.homeworks %}
        {{ hw.subject }} ({{ hw.lesson_date }}): {{ hw.text }}
        {% endfor %}
mode: single
```

## Мобильное приложение Home Assistant

Имя службы уведомления посмотрите у себя: Настройки → Устройства → приложение → уведомления.
Обычно это `notify.mobile_app_<телефон>`.

```yaml
alias: "Дневник — новая оценка"
trigger:
  - platform: event
    event_type: dnevnik_ru_new_marks
action:
  - action: notify.mobile_app_phone
    data:
      title: "🎒 Новая оценка — {{ trigger.event.data.child }}"
      message: >-
        {% for m in trigger.event.data.marks %}
        {{ m.subject }}: {{ m.value }} ({{ m.set_at_local }})
        {% endfor %}
mode: single
```

Только двойки и тройки — отфильтруйте список в шаблоне:

```yaml
message: >-
  {% for m in trigger.event.data.marks if m.value in ['2', '3'] %}
  {{ m.subject }}: {{ m.value }} ({{ m.set_at_local }})
  {% endfor %}
```

Если после фильтра текст пустой, действие можно обернуть в условие
«шаблон не пустой», чтобы не приходило пустое уведомление.

## Max (MaxNotify)

[MaxNotify](https://github.com/kai-zer-ru/max-notify-ha) отправляет сообщение в личный чат,
группу или канал Max. Сначала установите и настройте MaxNotify, затем подставьте свой
`entity_id` службы уведомления.

```yaml
alias: "Дневник — новая оценка в Max"
trigger:
  - platform: event
    event_type: dnevnik_ru_new_marks
action:
  - action: max_notify.send_message
    data:
      send_keyboard: true
      notify: true
      entity_id:
        - notify.maxnotify_webhook_chat_1111111111111111
      title: "🎒 Новая оценка — {{ trigger.event.data.child }}"
      message: >-
        {% for m in trigger.event.data.marks %}
        {{ m.subject }}: {{ m.value }} ({{ m.set_at_local }})
        {% endfor %}
mode: single
```

Telegram и другие интеграции уведомлений подключаются так же: меняется только действие.
Триггер — одно из трёх событий выше.

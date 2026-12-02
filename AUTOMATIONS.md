# Автоматизации

Интеграция не шлёт сообщения сама. После каждого удачного опроса она сравнивает
оценки с тем, что уже видела, и при новых оценках кладёт событие на шину
Home Assistant. На это событие вешается любая автоматизация.

Вернуться к обзору: [README.md](README.md). Карточки дашборда: [CARDS.md](CARDS.md).

## Событие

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

При **первом** запуске все текущие оценки помечаются уже виденными, и событие не приходит.
Иначе в первый же вечер пришли бы все оценки за две недели. После перезапуска Home Assistant
старые оценки тоже не объявляются снова: список виденных id хранится на диске.

Сенсор «Новые оценки» показывает, сколько оценок пришло в последнем цикле, и на следующем
цикле обнуляется. Для уведомления удобнее событие: в нём есть сами оценки, а не только число.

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

Telegram и другие интеграции уведомлений подключаются так же: триггер всегда
`dnevnik_ru_new_marks`, меняется только действие.

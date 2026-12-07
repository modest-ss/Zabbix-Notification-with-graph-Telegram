# ZNT Modern — экспериментальный AlertScript

Один запускаемый Zabbix скрипт. Никаких дополнительных серверов, Docker, базы данных, polling, Grafana или публичного сайта. Python-библиотеки requests и matplotlib устанавливаются в изолированное окружение один раз.

**Основа совместимости:** ZNT Дмитрия Соколова (MIT), продолжение [monteg-g/Zabbix-Notification-with-graph-Telegram](https://github.com/monteg-g/Zabbix-Notification-with-graph-Telegram) на коммите `ae329eb04a962dbdeb1f4b8852e722a441bd8b0c` (18.12.2025). Это новый опциональный отправитель для прежнего XML-контракта, а не изменённая копия всех файлов исходного проекта. Старый скрипт сохраняется для отката. Сохранены лицензия и авторство шаблона.

## Установка

На сервере Zabbix (Debian/Ubuntu, для других дистрибутивов установите эквивалент Python/venv):

```bash
sudo apt install python3 python3-venv
cd modern
sudo bash install.sh
sudoedit /usr/lib/zabbix/alertscripts/znt-modern/znt-modern.json
```

Если в `zabbix_server.conf` задан другой `AlertScriptsPath`, укажите его первым параметром `install.sh`. Скрипт не меняет конфигурацию сервера. Для установки Python-библиотек нужен доступ к PyPI или локальному зеркалу. Конфиг с секретами не коммитить.

В JSON задайте 4 значения: `zabbix_url` — базовый URL frontend без `api_jsonrpc.php`; `frontend_url` — адрес, доступный с телефона, например через VPN; `zabbix_token` — API-токен пользователя с доступом **только на чтение** необходимых групп узлов и методов `item.get`, `history.get`, `event.get`, `trigger.get`; `telegram_token` — токен бота от @BotFather. Для своего CA можно указать путь к PEM в `zabbix_ca` (по умолчанию TLS проверяется). Используйте HTTPS, либо доверенный loopback для HTTP; не выключайте проверку TLS. `mode` — `both` (по умолчанию), `rich` или `classic`.

## Пробное уведомление

Откройте личный чат бота и отправьте `/start`. Узнайте числовой Chat ID своим обычным способом (например, `getUpdates` собственного бота при отсутствии webhook; не отдавайте токен сторонним сервисам). Затем:

```bash
sudo -u zabbix /usr/lib/zabbix/alertscripts/znt-modern.sh YOUR_CHAT_ID 'Test' 'Test' --demo
```

Это тестовые искусственные данные, не данные вашего Zabbix. Должны появиться Rich Message с графиками и отдельный виджет. Если Rich Message явно отклонён Telegram (400/404), скрипт использует текст + PNG/альбом. В группах виджет не отправляется. Поддержка нового интерфейса зависит от версии клиента Telegram. Сетевой таймаут не трактуется как отказ: результат отправки может быть неизвестен; повторная отправка со стороны Zabbix иногда даёт дубль.

## Настройка в Zabbix

1. Alerts → Media types → Create media type. Name `ZNT Modern`, Type `Script`, Script name `znt-modern.sh`.
2. Три параметра в точном порядке: `{ALERT.SENDTO}`, `{ALERT.SUBJECT}`, `{ALERT.MESSAGE}`. Не передавайте токены через аргументы.
3. Message templates: Problem — тема `🔴 {EVENT.SEVERITY} | {EVENT.NAME}`; Recovery — тема `🟢 RESOLVED | {EVENT.NAME}`; Update — тема `🔵 UPDATE | {EVENT.NAME}`. В тело всех трёх вставить текст файла `actions-modern.example`. В Recovery можно добавить в CDATA строки `Восстановление: {EVENT.RECOVERY.DATE} {EVENT.RECOVERY.TIME}` и `Длительность: {EVENT.DURATION}`. Сначала используйте тестовую Action и тестовый чат.
4. Users → Media: тип `ZNT Modern`, Send to — числовой Chat ID; для темы форума `-100...:123`. Убедитесь, что бот имеет право писать в чат и отправлять медиа.
5. В Trigger actions выберите отправку этому пользователю через `ZNT Modern` для Problem/Recovery/Update. Исходный Telegram Media Type не удаляйте. Включайте только один тип в рабочей Action после теста, иначе будут дубли.

Скрипт рассчитан на обычные триггерные события. Настройки XML `graphs`, `graphs_period`, ID элементов (до 4), теги, ссылки и `ZNTSettings` совместимы с документированным подмножеством старого формата. Поддерживаются числовые ID, а не поиск пользователя Telegram по имени.
Обогащение API ограничено ориентировочно 15 секундами; если ваш Zabbix прерывает скрипт раньше, проверьте тайм-ауты и тестируйте при реальной нагрузке. При недоступном API отправляется основное сообщение без части статистики.

## Управление тегами

| Tag | Value | Действие |
|---|---|---|
| ZNTSettings | `period=3600` | Графики за час |
| ZNTSettings | `period=86400` | За сутки (по умолчанию) |
| ZNTSettings | `period=604800` | За неделю |
| ZNTSettings | `format=rich` | Только Rich Message, при отказе обычный текст + PNG |
| ZNTSettings | `format=both` | Rich Message и дополнительный виджет в личном чате |
| ZNTSettings | `format=widget` | Синоним `both`, основной текст не теряется |
| ZNTSettings | `format=classic` | Обычное сообщение + PNG-альбом |
| ZNTSettings | `gallery=slideshow` | Нативная карусель графиков |
| ZNTSettings | `gallery=collage` | Нативный коллаж графиков |
| ZNTSettings | `no_graph` | Без запросов истории и графиков; счётчики событий остаются |
| ZNTSettings | `not_notify` | Без звука |
| ZNTSettings | `no_alert` | Не отправлять событие |
| ZNTMentions | `@username` | Упоминание |

## Как рассчитываются данные

- `event.get`: число новых PROBLEM-событий данного триггера за скользящие 24 ч и 7 дней. Это число событий, не число уведомлений и не MTBF. Зависит от хранения событий Zabbix и прав API.
- `history.get`: Last/Min/Avg/Max по доступным числовым значениям (среднее арифметическое наблюдений); не больше 20 000 значений на метрику. Неполная история маркируется. Пропуски не заменяются нулями. Данные не запрашиваются через внутренние PHP-страницы. Долгосрочный `trend.get` пока не реализован.
- ICMP: однозначный активный `icmpping` узла, 24 часа. Отображается доля успешных проб, число проб, график UP/DOWN. При простом фиксированном интервале дополнительно оцениваются доля покрытого наблюдениями времени и доступность только в наблюдавшееся время. Это **не SLA**: отсутствие данных — неизвестность, а не DOWN. Если нет ICMP или история неоднозначна/усечена — процент не выдумывается.
- Графики PNG строятся локально, в UTC. В HTML-виджете отображается компактная выборка одной метрики и почасовое состояние ICMP: зелёный — только успешные пробы, красный — только неуспешные, жёлтый — смешанные, серый — нет данных. Виджет показывает снимок на момент отправки, не live-dashboard; сервер обработчика не нужен.
- Ссылки на `tr_events.php`, историю метрик, пользовательский URL триггера и поиск узла. Доступность из Telegram определяется вашей сетью/VPN. Никакие управляющие команды в Zabbix не исполняются.

## Предпросмотр без Telegram и токенов

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-modern.txt
.venv/bin/python zbxTelegramModern.py 0 demo demo --demo --preview preview
.venv/bin/python -m unittest -v test_modern.py
```

`preview/rich-message-preview.html` — локальное отображение содержания (не рендер Telegram), `widget.html` — фактический HTML, `graph*.png` — изображения, `rich-message.json` — параметры настоящего метода `sendRichMessage`. Для виджета обязательна проверка на реальном клиенте Telegram.

## Совместимость и ограничения

Это первоначальная тестовая версия; не проверена на живом Zabbix 8.0 или с реальным Bot API. Локальные unit-тесты и генерация PNG — не интеграционное тестирование. Не заменяет все особенности ZNT: старые графики `graph_pie`, `graph_stacked`, `graph_exploded`, Excel-дежурства, кэш имён чатов, старые callback-клавиатуры и водяные знаки оставлены в исходном отправителе. Миграция конфига ручная; не смешивайте старые и новые Python-зависимости. Нет фонового обновления виджетов и управления триггерами. Основной Rich Message содержит статические графики, не интерактивные графики с обращением к API.

Спецификации: [Telegram Bot API](https://core.telegram.org/bots/api#sendrichmessage), [HTML Widgets](https://core.telegram.org/bots/widgets), [Zabbix history.get](https://www.zabbix.com/documentation/8.0/en/manual/api/reference/history/get), [event.get](https://www.zabbix.com/documentation/8.0/en/manual/api/reference/event/get).

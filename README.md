# Cold Call Audit — аудит холодных звонков B2B

**Цифровой РОП для отдела продаж:** загрузите запись звонка — получите жёсткий разбор по конверсии, без воды и субъективных оценок.

Система сама распознаёт речь (Yandex SpeechKit) и проводит аудит по единым правилам продаж через российские LLM (**GigaChat** или **YandexGPT**).

---

## Зачем это нужно бизнесу

Ручной разбор звонков отнимает часы у РОПа и даёт разный результат в зависимости от настроения.  
**Cold Call Audit** стандартизирует контроль качества:

| Было | Стало |
|------|--------|
| «Послушал на бегу — вроде нормально» | Чёткие пропуски по 7 блокам холодного звонка |
| Разные стандарты у разных руководителей | Один промпт-стандарт для всей команды |
| Обратная связь через дни | Результат после обработки записи |
| Данные у зарубежных сервисов | Стек на Yandex Cloud / GigaChat |

**Кому подходит:** B2B-отделы продаж, аутсорсинг холодного обзвона, франшизы и сети с единым скриптом звонка.

---

## Что проверяет система

Роль модели — **строгий РОП**. Оцениваются только конверсионные действия:

1. **Приветствие и представление** компании  
2. **Выход на ЛПР** (прохождение секретаря)  
3. **Открытые вопросы** и выявление боли  
4. **Презентация ценности** — не чтение прайса  
5. **Отработка возражений** («дорого», «уже есть поставщик»)  
6. **Инициатива** — менеджер ведёт диалог, а не оправдывается  
7. **Закрытие на следующий шаг** — встреча / КП с дедлайном  

На выходе — короткий список конкретных доработок в духе:  
*«Не увидел закрытия на встречу с датой. Рекомендую это исправить.»*

---

## Как это работает

```text
Запись звонка (mp3 / ogg / wav / flac)
        ↓
Yandex SpeechKit — транскрипт со спикерами
        ↓
GigaChat или YandexGPT — аудит по правилам РОПа
        ↓
Веб-интерфейс + история в Postgres
```

1. Откройте веб-страницу  
2. Загрузите запись звонка  
3. Дождитесь транскрибации и аудита  
4. Получите рекомендации и полный текст разговора  

---

## Быстрый старт

### Вариант A — Docker (рекомендуется)

1. Скопируйте настройки:

```bash
cp .env.example .env
```

2. Заполните ключи в `.env` (см. раздел ниже).  
3. Запустите:

```bash
docker compose up --build
```

4. Откройте в браузере: [http://localhost:8000](http://localhost:8000)

Поднимаются два сервиса:
- **web** — интерфейс и API  
- **db** — Postgres для истории аудитов  

### Вариант B — локально

```bash
pip install -r requirements.txt
cp .env.example .env
# заполните .env
uvicorn app:app --reload --host 0.0.0.0 --port 8000
```

---

## Что нужно настроить один раз

### 1. Yandex Cloud (распознавание речи)

Нужны бакет Object Storage и сервисный аккаунт с правами SpeechKit + загрузка в хранилище.

```bash
yc iam service-account create --name speechkit-bot
yc iam service-account list

yc resource-manager folder add-access-binding <FOLDER_ID> \
  --role ai.speechkit-stt.user \
  --subject serviceAccount:<SERVICE_ACCOUNT_ID>

yc resource-manager folder add-access-binding <FOLDER_ID> \
  --role storage.uploader \
  --subject serviceAccount:<SERVICE_ACCOUNT_ID>

yc iam api-key create --service-account-name speechkit-bot
yc iam access-key create --service-account-name speechkit-bot
yc storage bucket create --name my-audio-bucket-<unique-suffix>
```

В `.env`:

| Переменная | Назначение |
|------------|------------|
| `YANDEX_API_KEY` | API-ключ (SpeechKit и при необходимости YandexGPT) |
| `YANDEX_FOLDER_ID` | ID каталога в Yandex Cloud |
| `YANDEX_BUCKET_NAME` | Имя бакета для аудио |
| `YANDEX_ACCESS_KEY_ID` | Статический ключ Object Storage |
| `YANDEX_SECRET_ACCESS_KEY` | Секрет Object Storage |

### 2. Модель для аудита

Выберите провайдера: `LLM_PROVIDER=gigachat` или `LLM_PROVIDER=yandex`.

**GigaChat** — быстрые ответы, длинный контекст, выгодные лимиты:

```env
LLM_PROVIDER=gigachat
GIGACHAT_AUTH_DATA=...
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_MODEL=GigaChat-Pro
```

**YandexGPT** — строже следует запретам и структуре промпта:

```env
LLM_PROVIDER=yandex
YANDEX_MODEL=yandexgpt
```

Полный шаблон переменных — в файле [`.env.example`](.env.example).

---

## Что получает заказчик

- **Единый стандарт** качества холодных звонков  
- **Прозрачная обратная связь** менеджерам без долгих совещаний  
- **История аудитов** в базе — можно смотреть динамику команды  
- **Российский стек** — SpeechKit + GigaChat / YandexGPT  
- **Простой UI** — без Telegram-бота, всё в браузере  

Правила аудита лежат в [`prompt.md`](prompt.md) — их можно адаптировать под скрипт вашей компании.

---

## Структура проекта

```text
app.py              — веб-сервер (FastAPI)
services.py         — SpeechKit, LLM, база данных
prompt.md           — правила аудита РОПа
templates/          — страницы интерфейса
static/             — стили и скрипты
docker-compose.yml  — web + Postgres
changes.txt         — список изменений относительно исходной версии
```

---

## Важно знать

- Длинная запись может обрабатываться несколько минут — это нормально.  
- Форматы аудио для SpeechKit: **mp3, ogg, wav, flac**.  
- Таблица аудитов создаётся автоматически при первом запуске.  
- Секреты храните только в `.env` — файл не попадает в репозиторий.

---

## Автор

Репозиторий: [github.com/BeastHealer](https://github.com/BeastHealer)

Готово к пилоту на реальных звонках вашей команды продаж.  
Если нужна адаптация критериев под ваш скрипт или встраивание в CRM — пишите через GitHub.

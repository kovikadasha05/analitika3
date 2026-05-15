# AI Data Analyst — Агентный анализ данных с GigaChat

**Streamlit-приложение**, которое загружает CSV/Excel файлы и проводит автоматический анализ данных с помощью языковой модели GigaChat в **агентном режиме**. Модель самостоятельно генерирует и выполняет Python-код (Pandas, Matplotlib, Seaborn), возвращая статистику, графики и текстовые выводы.


## Установка и запуск

### 1. Получите API-credentials

1. Зарегистрируйтесь в [SberCloud Studio](https://developers.sber.ru/studio).
2. Создайте проект → **GigaChat API**.
3. Скопируйте строку **Client Credentials** (вида `ключ:секрет` в Base64).

### 2. Установите зависимости

```bash
pip install streamlit requests pandas openpyxl matplotlib seaborn pyarrow

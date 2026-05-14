"""
Установка зависимостей:
    pip install streamlit requests pandas openpyxl matplotlib seaborn pyarrow

Получить credentials:
    https://developers.sber.ru/studio  →  Создать проект →  GigaChat API
    Скопируй строку "Авторизационные данные" (Client Credentials)

Запуск:
    python -m streamlit run app.py
=============================================================
"""

import os
import io
import sys
import json
import uuid
import base64
import textwrap
import tempfile
import subprocess
import traceback
import requests
import urllib3

import streamlit as st
import pandas as pd


GIGACHAT_CREDENTIALS = "MDE5ZTI2ZDUtNTA3OC03ODgwLTg1OTYtNWQ0YTM0Y2I2YjgxOjE5OWVkZDY0LTVlZTMtNGUxNi04YzhiLWE0NzYxYWQ4MTFjNQ=="


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ──────────────────────────────────────────────
# Конфигурация страницы
# ──────────────────────────────────────────────
st.set_page_config(
    page_title="AI Data Analyst — GigaChat",
    page_icon="🤖",
    layout="wide",
)


# ──────────────────────────────────────────────
# GigaChat: получение OAuth-токена
# ──────────────────────────────────────────────

def get_gigachat_token(credentials: str) -> str:
    """
    Обменивает Client Credentials на временный access_token.
    Токен живёт 30 минут.
    """
    url = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    headers = {
        "Authorization": f"Basic {credentials}",
        "Content-Type": "application/x-www-form-urlencoded",
        "RqUID": str(uuid.uuid4()),
    }
    response = requests.post(
        url,
        headers=headers,
        data={"scope": "GIGACHAT_API_PERS"},
        verify=False,  # Сертификат Минцифры — отключаем проверку
        timeout=15,
    )
    response.raise_for_status()
    return response.json()["access_token"]


# ──────────────────────────────────────────────
# GigaChat: один запрос к Chat API
# ──────────────────────────────────────────────

def gigachat_chat(token: str, model: str, messages: list, functions: list = None) -> dict:
    """
    Отправляет запрос к GigaChat Chat Completions API.
    Возвращает полный JSON-ответ.
    """
    url = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


    serialized_messages = []
    for msg in messages:
        if isinstance(msg, dict):
            serialized_messages.append(msg)
        else:
            # Объект с атрибутами (ответ от предыдущего вызова)
            d = {"role": msg.role, "content": msg.content or ""}
            # GigaChat использует function_call, а не tool_calls
            if hasattr(msg, "function_call") and msg.function_call:
                d["function_call"] = {
                    "name": msg.function_call.name,
                    "arguments": msg.function_call.arguments,
                }
            serialized_messages.append(d)

    payload = {
        "model": model,
        "messages": serialized_messages,
        "temperature": 0.2,
        "function_call": "auto",  
    }


    if functions:
        payload["functions"] = functions

    response = requests.post(
        url,
        headers=headers,
        json=payload,
        verify=False,
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


# ──────────────────────────────────────────────
# Загрузка датасета
# ──────────────────────────────────────────────

def load_dataframe(uploaded_file) -> pd.DataFrame:
    """Загружает CSV или Excel файл в DataFrame."""
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        for enc in ("utf-8", "utf-8-sig", "cp1251", "latin-1"):
            try:
                uploaded_file.seek(0)
                return pd.read_csv(uploaded_file, encoding=enc)
            except UnicodeDecodeError:
                continue
        raise ValueError("Не удалось определить кодировку CSV-файла.")
    elif name.endswith((".xlsx", ".xls")):
        return pd.read_excel(uploaded_file)
    else:
        raise ValueError("Поддерживаются только файлы .csv и .xlsx / .xls")


# ──────────────────────────────────────────────
# Краткое описание датасета для промпта
# ──────────────────────────────────────────────

def build_dataset_summary(df: pd.DataFrame) -> str:
    buf = io.StringIO()
    buf.write(f"Размер: {df.shape[0]} строк × {df.shape[1]} столбцов\n\n")
    buf.write("Столбцы и типы:\n")
    for col, dtype in df.dtypes.items():
        buf.write(f"  • {col}: {dtype}\n")
    buf.write("\nПервые 5 строк:\n")
    buf.write(df.head().to_string())
    buf.write("\n\nПропущенные значения:\n")
    buf.write(df.isnull().sum().to_string())
    return buf.getvalue()


# ──────────────────────────────────────────────
# Выполнение Python-кода в подпроцессе
# ──────────────────────────────────────────────

def execute_python_code(code: str, df: pd.DataFrame, timeout: int = 30) -> dict:
    """
    Запускает код агента в изолированном subprocess.
    Датасет передаётся через временный Parquet-файл.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        data_path = os.path.join(tmp_dir, "dataset.parquet")
        plot_path = os.path.join(tmp_dir, "plot.png")
        df.to_parquet(data_path, index=False)

        wrapper = textwrap.dedent(f"""
import warnings
warnings.filterwarnings('ignore')
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import seaborn as sns
import numpy as np

df = pd.read_parquet({repr(data_path)})
PLOT_PATH = {repr(plot_path)}

# ──── Код агента ────
{code}
# ───────────────────

# Автосохранение открытых фигур
try:
    if plt.get_fignums():
        plt.tight_layout()
        plt.savefig(PLOT_PATH, dpi=120, bbox_inches='tight')
        plt.close('all')
except Exception:
    pass
""")

        script_path = os.path.join(tmp_dir, "agent_script.py")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(wrapper)

        try:
            proc = subprocess.run(
                [sys.executable, script_path],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmp_dir,
            )
            stdout = proc.stdout.strip()
            stderr = proc.stderr.strip()
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": f"⏱ Таймаут ({timeout} сек).", "plot_base64": None}
        except Exception as exc:
            return {"stdout": "", "stderr": str(exc), "plot_base64": None}

        plot_b64 = None
        if os.path.exists(plot_path):
            with open(plot_path, "rb") as f:
                plot_b64 = base64.b64encode(f.read()).decode("utf-8")

        return {"stdout": stdout, "stderr": stderr, "plot_base64": plot_b64}


# ──────────────────────────────────────────────
# Агентный цикл с GigaChat
# ──────────────────────────────────────────────

def run_agent_loop(df: pd.DataFrame, credentials: str, model: str, timeout: int = 30,
                   user_context: str = "") -> dict:
    """
    Агентный цикл:
      1. Отправляем описание датасета и пользовательские требования в GigaChat.
      2. GigaChat вызывает функцию python_executor с кодом.
      3. Выполняем код, возвращаем результат (валидный JSON).
      4. Повторяем до финального ответа.
    """
    # Получаем токен
    token = get_gigachat_token(credentials)


    functions = [
        {
            "name": "python_executor",
            "description": (
                "Выполняет Python-код для анализа датасета. "
                "Датасет уже загружен в переменную df (pandas DataFrame). "
                "Выводи метрики через print(). "
                "Графики сохраняй через plt.savefig(PLOT_PATH)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "Валидный Python-код для выполнения.",
                    }
                },
                "required": ["code"],
            },
        }
    ]

    system_prompt = (
        "Ты опытный аналитик данных. Тебе предоставлен датасет. "
        "Используй функцию python_executor для выполнения кода анализа. "
        "Переменная df уже загружена. Для графиков используй PLOT_PATH. "
        "Выполни: описательную статистику, анализ пропусков, "
        "распределения числовых переменных, корреляционный анализ. "
        "Перед вызовом df.corr() ОБЯЗАТЕЛЬНО отбери только числовые столбцы: "
        "numerical_df = df.select_dtypes(include='number') или используй pd.to_numeric с errors='coerce'. "
        "Финальные выводы дай на русском языке."
    )

    dataset_summary = build_dataset_summary(df)
    user_message = f"Проанализируй следующий датасет:\n\n{dataset_summary}"


    if user_context.strip():
        user_message += f"\n\nДополнительные требования пользователя:\n{user_context.strip()}"

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]

    all_stdout_parts = []
    all_plots = []
    final_text = ""
    max_iterations = 6

    for iteration in range(max_iterations):
        response_json = gigachat_chat(token, model, messages, functions)
        choice = response_json["choices"][0]
        finish_reason = choice.get("finish_reason", "")
        message = choice["message"]

        # Добавляем ответ ассистента в историю
        messages.append(message)

        func_call = message.get("function_call")

        if func_call and func_call.get("name") == "python_executor":
  
            raw_args = func_call.get("arguments", "{}")
            if isinstance(raw_args, str):
                args = json.loads(raw_args)
            else:
                args = raw_args

            code = args.get("code", "")


            exec_result = execute_python_code(code, df, timeout=timeout)
            stdout = exec_result["stdout"]
            stderr = exec_result["stderr"]
            plot_b64 = exec_result["plot_base64"]

            if stdout:
                all_stdout_parts.append(stdout)
            if plot_b64:
                all_plots.append(plot_b64)

            tool_result_dict = {
                "stdout": stdout,
                "stderr": stderr,
                "plot_generated": bool(plot_b64),
            }
            tool_result_json = json.dumps(tool_result_dict, ensure_ascii=False)


            messages.append({
                "role": "function",
                "name": "python_executor",
                "content": tool_result_json,
            })

        elif finish_reason == "stop":
            final_text = message.get("content", "")
            break

        else:
            final_text = message.get("content", f"Завершено: {finish_reason}")
            break

    return {
        "final_text": final_text,
        "all_stdout": "\n\n".join(all_stdout_parts),
        "all_plots": all_plots,
    }


# ──────────────────────────────────────────────
# Streamlit UI
# ──────────────────────────────────────────────

st.title("🤖 AI Data Analyst — GigaChat")
st.caption("Загрузите CSV или Excel — GigaChat проанализирует данные через агентный цикл с выполнением кода.")

# ── Боковая панель: модель + требования ──
with st.sidebar:
    st.header("⚙️ Настройки")

    model_choice = st.selectbox(
        "Модель GigaChat",
        options=[
            "GigaChat",
            "GigaChat-Plus",
            "GigaChat-Pro",
            "GigaChat-Max",
        ],
        index=2,
        help="Pro и Max лучше справляются с анализом данных",
    )

    exec_timeout = st.slider(
        "Таймаут выполнения кода (сек)",
        min_value=10,
        max_value=120,
        value=30,
    )

    st.markdown("---")
    st.subheader("Дополнительные требования")
    user_context = st.text_area(
        "Укажите, на что обратить внимание или специфические пожелания к анализу",
        placeholder="Например: проверь выбросы в столбце 'Цена', построй гистограмму по 'Возраст', "
                    "сравни группы по 'Регион'",
        height=120,
    )
    st.caption("Эти требования будут добавлены в запрос к ассистенту.")

    st.markdown("---")
    st.markdown(
        "**Как использовать:**\n"
        "1. Выберите модель\n"
        "2. Загрузите файл\n"
        "3. При необходимости впишите дополнительные указания\n"
        "4. Нажмите «Анализировать»"
    )

# ── Загрузка файла ──
uploaded_file = st.file_uploader(
    "Загрузите файл данных",
    type=["csv", "xlsx", "xls"],
    help="Поддерживаются CSV и Excel (.xlsx / .xls)",
)

df = None
if uploaded_file is not None:
    try:
        df = load_dataframe(uploaded_file)
        st.success(
            f"✅ Файл загружен: **{uploaded_file.name}** — "
            f"{df.shape[0]} строк, {df.shape[1]} столбцов"
        )
    except Exception as e:
        st.error(f"❌ Ошибка при чтении файла: {e}")

# ── Предварительный просмотр ──
if df is not None:
    with st.expander("Предварительный просмотр данных", expanded=True):
        st.dataframe(df.head(10), use_container_width=True)
        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Строк", df.shape[0])
        with col2:
            st.metric("Столбцов", df.shape[1])
        with col3:
            st.metric("Пропущенных значений", int(df.isnull().sum().sum()))

# ── Кнопка анализа ──
analyze_clicked = st.button(
    "Анализировать",
    type="primary",
    disabled=(df is None),
    use_container_width=True,
)

if analyze_clicked:
    if df is None:
        st.error("❌ Сначала загрузите файл данных.")
        st.stop()

    if not GIGACHAT_CREDENTIALS or GIGACHAT_CREDENTIALS == "==":
        st.error("❌ Вставьте ваши GigaChat Credentials в переменную GIGACHAT_CREDENTIALS в начале файла app.py")
        st.stop()

    st.markdown("---")
    st.subheader("🔄 Агентный анализ")

    status_placeholder = st.empty()
    progress_bar = st.progress(0, text="Инициализация...")

    try:
        status_placeholder.info("⏳ Получаем токен и отправляем запрос к GigaChat...")
        progress_bar.progress(15, text="Авторизация в GigaChat...")

        status_placeholder.info("⏳ GigaChat генерирует код анализа...")
        progress_bar.progress(30, text="LLM генерирует код...")

        result = run_agent_loop(
            df,
            credentials=GIGACHAT_CREDENTIALS,
            model=model_choice,
            timeout=exec_timeout,
            user_context=user_context,
        )

        progress_bar.progress(100, text="Готово!")
        status_placeholder.success("✅ Анализ завершён!")

    except requests.HTTPError as exc:
        progress_bar.empty()
        status_placeholder.empty()
        st.error(f"❌ Ошибка API GigaChat: {exc.response.status_code} — {exc.response.text}")
        st.stop()
    except Exception as exc:
        progress_bar.empty()
        status_placeholder.empty()
        st.error(f"❌ Ошибка во время анализа: {exc}")
        with st.expander("Подробности ошибки"):
            st.code(traceback.format_exc())
        st.stop()

    # ── Вывод результатов ──

    # 1. Финальный текст от GigaChat (инсайты)
    if result["final_text"]:
        st.markdown("---")
        st.subheader("💡 Инсайты и выводы")
        st.markdown(result["final_text"])

    # 2. Текстовый вывод кода (метрики)
    if result["all_stdout"]:
        st.markdown("---")
        st.subheader("📊 Метрики (вывод кода)")
        st.code(result["all_stdout"], language="")

    # 3. Графики
    if result["all_plots"]:
        st.markdown("---")
        st.subheader(f"📈 Графики ({len(result['all_plots'])} шт.)")
        for idx, plot_b64 in enumerate(result["all_plots"], start=1):
            plot_bytes = base64.b64decode(plot_b64)
            st.image(plot_bytes, caption=f"График {idx}", use_container_width=True)

    if not result["final_text"] and not result["all_stdout"] and not result["all_plots"]:
        st.warning("⚠️ Агент не вернул результатов. Попробуйте выбрать модель GigaChat-Pro или GigaChat-Max.")
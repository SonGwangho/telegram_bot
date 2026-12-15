import os
from dotenv import load_dotenv

load_dotenv()

admin_user_id = os.getenv("admin_user_id")
admin_chat_id = os.getenv("admin_chat_id")
start_chat_id = os.getenv("start_chat_id")
stop_chat_id = os.getenv("stop_chat_id")

telegram_token = os.getenv("telegram_token")
attendance_api_url = os.getenv(
    "attendance_api_url", "http://127.0.0.1:18081/api/attendance"
)
ai_provider = (os.getenv("AI_PROVIDER") or "openai").strip().lower()
openai_api_key = (os.getenv("OPENAI_API_KEY") or os.getenv("openai_api_key") or "").strip()
openai_model = (os.getenv("OPENAI_MODEL") or os.getenv("openai_model") or "").strip() or "gpt-5.4-mini"
openai_billing_day = os.getenv("OPENAI_BILLING_DAY", "1")
openai_monthly_credit_usd = os.getenv("OPENAI_MONTHLY_CREDIT_USD", "100")
gemini_api_key = os.getenv("gemini_api_key")
gemini_model = os.getenv("gemini_model")
gemini_model_lite = os.getenv("gemini_model_lite")
gemini_data_file = os.getenv("gemini_data_file")
gemini_backup_dir = os.getenv("gemini_backup_dir")

"""نقطة دخول Vercel: بتلف تطبيق FastAPI في Mangum عشان يشتغل كـ Serverless Function."""
import sys
from pathlib import Path

# ملفات المشروع في جذر الريبو، والدالة بتشتغل من فولدر api/ — بنضيف الأب للمسار
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mangum import Mangum  # noqa: E402

from main import app  # noqa: E402

handler = Mangum(app, lifespan="off")

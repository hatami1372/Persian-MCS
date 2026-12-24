# Persian-MCS — کاتالوگ موسیقی

این مخزن فقط کاتالوگ عمومی برنامهٔ **Persian Music Cloud** و ابزار ساخت/اعتبارسنجی آن را نگه می‌دارد؛ کد کامل برنامه اینجا نیست.

## نشانی همگام‌سازی در برنامه

در تنظیمات برنامه، بخش «همگام‌سازی کاتالوگ گیت‌هاب» این نشانی HTTPS را وارد کنید:

```text
https://raw.githubusercontent.com/hatami1372/Persian-MCS/main/catalog/index.json
```

## فایل‌ها

| فایل | نقش |
| --- | --- |
| `catalog/catalog.json` | دیتابیس کاتالوگ: آهنگ‌ها، هنرمندان، آلبوم‌ها و سبک‌ها |
| `catalog/state.json` | حافظهٔ کرالر برای جلوگیری از پردازش دوبارهٔ پست‌های قبلی |
| `catalog/index.json` | فهرست اسناد کاتالوگ برای برنامه |
| `tools/build_catalog.py` | جمع‌آوری کاتالوگ از biamusic.ir |
| `tool/validate_catalog.dart` | اعتبارسنجی خروجی با مدل‌های واقعی برنامه |
| `.github/workflows/catalog.yml` | اجرای روزانه/دستی، اعتبارسنجی و commit خودکار |

## اکشن گیت‌هاب

- اجرای دستی: تب **Actions** → workflow **Build music catalog** → **Run workflow**
- اجرای زمان‌بندی‌شده: روزانه ساعت `03:00 UTC`
- پیش از هر اجرا باید `PERMISSION.md` کامل باشد؛ در غیر این صورت اسکریپت کرالر عمداً متوقف می‌شود.
- در `Settings → Actions → General → Workflow permissions` گزینهٔ **Read and write permissions** فعال باشد.

هیچ توکن، رمز یا کلید خصوصی در این مخزن قرار نمی‌گیرد.

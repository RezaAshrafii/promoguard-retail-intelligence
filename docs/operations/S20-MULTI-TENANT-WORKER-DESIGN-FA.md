# طراحی لازم برای خروج از local_demo_only

این سند تصمیم معماری را جایگزین نمی‌کند. هدف آن این است که پیش از نوشتن login، tenant و worker چندگانه، قرارداد قابل بررسی آماده باشد. حالت پیش‌فرض API همچنان `local_demo_only` است.

## بستهٔ فعلی پایلوت تک‌سازمانی

در شاخهٔ فعلی یک مرز دسترسی **opt-in** برای پایلوت تک‌سازمانی اضافه شده است. این بسته فقط برای یک سازمان و یک service credential است و ادعای حساب کاربری چندنفره، OIDC یا انتشار عمومی ندارد.

- با `PROMOGUARD_DEPLOYMENT_SCOPE=single_tenant_pilot` فعال می‌شود.
- سه مقدار `PROMOGUARD_PILOT_API_KEY`، `PROMOGUARD_PILOT_ORGANIZATION_ID` و `PROMOGUARD_PILOT_PRINCIPAL_ID` باید از محیط امن تأمین شوند؛ secret داخل کد یا URL قرار نمی‌گیرد.
- تمام مسیرهای `/v1` به Bearer credential نیاز دارند و مقایسهٔ secret با زمان ثابت انجام می‌شود.
- dataset و report هنگام ایجاد با `organization_id` و `created_by` ثبت می‌شوند و خواندن، تاریخچه، retry و PDF با همان سازمان محدود می‌شوند.
- مسیرهای دریافت فایل از filesystem مانند `import-path`، `panels/validate`، `promotions`، `audits` و `dashboard/summary` در این حالت عمداً بسته‌اند؛ ورودی پایلوت باید upload یا dataset ID باشد.
- حالت فعلی هنوز تک‌سازمانی و تک‌فرایندی است؛ secret manager، حساب کاربری، نقش‌های مستقل، صف چندکارگره، TLS/reverse-proxy، rate limit و حذف/نگهداشت خودکار در این بسته پیاده نشده‌اند.

نمونهٔ حداقلی برای اجرای محلی پایلوت:

```powershell
$env:PROMOGUARD_DEPLOYMENT_SCOPE = "single_tenant_pilot"
$env:PROMOGUARD_PILOT_API_KEY = "یک-راز-تصادفی-حداقل-۳۲-کاراکتری"
$env:PROMOGUARD_PILOT_ORGANIZATION_ID = "pilot-company"
$env:PROMOGUARD_PILOT_PRINCIPAL_ID = "pilot-admin"
```

این نمونه برای مستندسازی قرارداد است؛ secret واقعی نباید در shell history، repository یا گزارش دمو ذخیره شود.

## وضعیت فعلی و چیزهایی که نباید به‌عنوان امنیت حساب شوند

- در حالت پیش‌فرض API فقط روی loopback پاسخ می‌دهد و یک runtime را با `RuntimeOwnershipLock` به یک فرایند محدود می‌کند. حالت opt-in پایلوت می‌تواند با تنظیم صریح شبکه از loopback خارج شود، اما بدون TLS/reverse-proxy و ممیزی forwarding نباید منتشر شود.
- در حالت پیش‌فرض dataset، report، cache و PDF مالک کاربر یا سازمان ندارند. در پایلوت تک‌سازمانی dataset و report با سازمان ثبت و در مسیرهای خواندن محدود می‌شوند؛ cache، PDF و backup هنوز مالکیت و حذف مستقل ندارند.
- مسیر import محلی برای دموی کنترل‌شده وجود دارد و باید در سرویس عمومی حذف شود.
- CORS، نام فایل، hash یا یک شناسهٔ قابل حدس مجوز دسترسی نیستند.
- backup و restore محلی وجود دارد، اما رمزگذاری، نگهداشت، RPO/RTO و مسئول عملیات هنوز تصویب نشده‌اند.

## تصمیم‌هایی که باید پیش از پیاده‌سازی گرفته شوند

| تصمیم | گزینه‌های نمونه | اثر فنی | وضعیت |
|---|---|---|---|
| هویت | OIDC سازمانی، حساب داخلی، سرویس هویت مجاز | ساخت و اعتبارسنجی token و session | نیازمند تصمیم مالک |
| سازمان | یک tenant برای هر شرکت، workspace چندعضوی | تعیین `organization_id` روی همهٔ اشیاء | نیازمند تصمیم مالک |
| پایگاه داده | PostgreSQL مدیریت‌شده یا نصب‌شده | تراکنش، index و جداسازی داده | نیازمند تصمیم زیرساخت |
| فایل | object storage رمزگذاری‌شده | dataset اصلی، PDF، cache و backup | نیازمند تصمیم حریم خصوصی |
| صف | worker با lease در DB، یا Redis/queue | retry، timeout و idempotency | نیازمند ظرفیت مورد توافق |
| حذف | TTL، درخواست مالک، legal hold | حذف dataset و مشتقات با رسید | نیازمند مالک داده |
| RPO/RTO | مقدار ساعتی/روزانهٔ توافق‌شده | تعداد backup و برنامهٔ restore | نیازمند توافق کتبی |

## مدل مالکیت پیشنهادی

هر شیء ذخیره‌شده باید این فیلدها را داشته باشد:

```text
organization_id
created_by
created_at
updated_at
retention_expires_at
source_provenance_sha256
```

دسترسی فقط با ترکیب هویت معتبر و `organization_id` مجاز باشد. مسیرهای زیر باید در هر خواندن، retry، PDF، cache و حذف همین کنترل را اجرا کنند:

```text
dataset -> report -> cache -> pdf -> backup manifest
```

شناسهٔ گزارش یا dataset به‌تنهایی bearer token نیست. پاسخ تاریخچه باید فقط اشیاء همان سازمان را برگرداند. لاگ audit باید actor، action، object type، object ID، organization، timestamp و نتیجه را ثبت کند؛ محتوای خام داده نباید داخل log قرار بگیرد.

## قرارداد job چندکارگره

وضعیت job:

```text
queued -> running -> ready
queued -> running -> failed
running -> expired -> retryable
```

هر claim باید اتمیک باشد و شامل این مقادیر شود:

```text
job_id
owner_id
lease_expires_at
attempt
idempotency_key
last_heartbeat_at
```

قواعد:

- فقط worker دارای lease معتبر مجاز به ثبت progress یا نتیجه است.
- worker دوم نمی‌تواند job دارای lease زنده را claim کند.
- پس از انقضا، claim دوباره فقط با افزایش `attempt` انجام شود.
- نتیجه با `idempotency_key` و hash ورودی ذخیره شود تا retry نتیجهٔ متناقض نسازد.
- سقف attempt، زمان اجرا، حجم upload و تعداد job هر سازمان باید محدود باشد.
- jobهای ناموفق نباید خودکار به نتیجهٔ موفق تبدیل شوند.
- PDF و cache باید از همان result hash استفاده کنند.

## طرح آزمون لازم قبل از فعال‌سازی

1. کاربر A dataset خود را می‌سازد و کاربر B با شناسهٔ A، مسیر PDF، retry و cache را امتحان می‌کند؛ همه باید `404` یا پاسخ مجوز امن بگیرند.
2. دو سازمان dataset و report همنام می‌سازند؛ فهرست هرکدام فقط اشیای خودش را نشان می‌دهد.
3. دو worker هم‌زمان یک job را claim می‌کنند؛ فقط یکی موفق می‌شود.
4. worker مالک lease را از دست می‌دهد؛ پس از زمان انقضا worker دوم با attempt جدید ادامه می‌دهد.
5. نتیجهٔ retry همان ورودی و idempotency key دوباره‌سازی نمی‌شود.
6. تغییر فایل ورودی cache قبلی را بی‌اعتبار می‌کند.
7. حذف dataset، report، cache و PDF را با reference مشترک و رسید بررسی می‌کنیم.
8. backup رمزگذاری‌شده restore می‌شود و RPO/RTO اندازه‌گیری‌شده ثبت می‌گردد.
9. reverse proxy، forwarding header، تونل و IPv4-mapped IPv6 در آزمون امنیت شبکه بررسی می‌شوند.
10. rate limit، سقف مصرف و رفتار upload بزرگ ثبت می‌شود.

## معیار خروج از گیت

این طراحی زمانی به implementation تبدیل شود که این موارد کتبی تأیید شده باشند:

- روش هویت و مسئول مدیریت حساب
- ساختار سازمان و نقش‌ها
- محل نگهداشت و رمزگذاری
- retention و حذف
- RPO و RTO
- ظرفیت و هزینهٔ مجاز
- بازبین مستقل امنیت و حریم خصوصی
- مالک دادهٔ پایلوت و محدودهٔ استفاده

تا آن زمان، پیاده‌سازی یک `owner_id` دستی، token داخل URL، tenant پیش‌فرض یا worker چندگانهٔ ظاهری ممنوع است؛ چنین چیزی فقط ظاهر کنترل را می‌سازد و جداسازی واقعی را ثابت نمی‌کند.

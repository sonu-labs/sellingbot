"""Core user-interface translations and currency helpers for TGA Store | API."""

from __future__ import annotations

LANGUAGES = {
    # Flag emojis have no Premium custom-emoji IDs in the bundled packs, so
    # language buttons use the Premium globe icon instead of a normal flag.
    "en": ("🌐", "English"),
    "ru": ("🌐", "Русский"),
    "ar": ("🌐", "العربية (Saudi Arabia)"),
    "zh": ("🌐", "中文"),
    "id": ("🌐", "Bahasa Indonesia"),
}
CURRENCIES = {"INR": ("₹", "Indian Rupee"), "USD": ("$", "US Dollar")}
USD_RATE = 100.0  # $1 = ₹100 everywhere. Balance is stored in INR.

TG_EMOJI = '<tg-emoji emoji-id="5866355487255039002">✈️</tg-emoji>'
WA_EMOJI = '<tg-emoji emoji-id="5935973359480213803">💬</tg-emoji>'
API_EMOJI = '<tg-emoji emoji-id="4994749624662098557">📚</tg-emoji>'
# Dashboard tagline icon: the 🚀 rendered as a Premium custom emoji (AdaptiveStatus pack).
ROCKET_EMOJI = '<tg-emoji emoji-id="5316571734604790521">🚀</tg-emoji>'
# Owner-requested dashboard tagline shown right under the welcome greeting.
FAST_BUYING_TAGLINE = (
    f"<p>{ROCKET_EMOJI} <b>𝖤𝗇𝗃𝗈𝗒 𝖥𝖺𝗌𝗍 𝖠𝖼𝖼𝗈𝗎𝗇𝗍 𝖻𝗎𝗒𝗂𝗇𝗀 𝖤𝗑𝗉𝖾𝗋𝗂𝖾𝗇𝖼𝖾 !!</b></p>"
)

TEXT = {
    "en": {
        "choose_language": (
            "<h2>🌐 Choose Your Language</h2>"
            "<blockquote>✨ <b>Personalize Your Interface</b><br>"
            "Select your preferred language below. You can change this anytime from "
            "<b>More → Settings</b>.</blockquote>"
        ),
        "choose_currency": (
            "<h2>💱 Choose Display Currency</h2>"
            "<blockquote>💰 <b>Wallet &amp; Price Display</b><br>"
            "All product prices and wallet balances will be shown in your chosen currency.</blockquote>"
        ),
        "saved": "✅ Preferences saved successfully.",
        "welcome": (
            f"<h2>{TG_EMOJI} TGA Store | API</h2>"
            "<blockquote>👋 <b>Welcome, {name}!</b></blockquote>"
            f"{FAST_BUYING_TAGLINE}"
            "<blockquote>📛 <b>User ID:</b> <code>{user_id}</code><br>"
            "💰 <b>Wallet Balance:</b> <code>{balance}</code></blockquote>"
            "<p>✨ <i>Select a service below to get started:</i></p>"
        ),
        "buy_tg": "Buy Telegram Account",
        "buy_wa": "Buy WhatsApp Account",
        "recharge": "Recharge",
        "account": "Account",
        "smm": "Social Media Services",
        "store": "Store",
        "api_docs": "API Docs",
        "more": "More",
        "support": "Support",
        "settings": "Settings",
        "back": "Back",
        "language": "Language",
        "currency": "Currency",
        "coming_soon": (
            f"<h2>{API_EMOJI} Developer API Documentation</h2>"
            "<blockquote>🚀 <b>Coming Soon</b> 🫠<br>"
            "Soon you will be able to connect directly to the <b>TGA Store API</b> "
            "to power your own automated selling bots, panels, and applications.</blockquote>"
            "<p>🔔 <i>High-speed endpoints, webhook delivery &amp; reseller pricing are on the way.</i></p>"
        ),
        "settings_title": (
            "<h2>⚙️ Preferences &amp; Settings</h2>"
            "<blockquote>🌐 <b>Language:</b> <code>{language}</code><br>"
            "💱 <b>Display Currency:</b> <code>{currency}</code></blockquote>"
            "<p>✨ <i>Tap an option below to customize your TGA Store | API experience:</i></p>"
        ),
        "more_title": (
            "<h2>➕ Wallet, Activity &amp; Tools</h2>"
            "<blockquote>💼 <b>Quick Access Center</b><br>"
            "Manage balance transfers, redeem promo codes, view purchase logs, "
            "and earn referral rewards from one dashboard.</blockquote>"
            "<p>👇 <i>Choose an option below:</i></p>"
        ),
        "balance": "Balance",
        "transfer": "Transfer Balance",
        "redeem": "Redeem",
        "history": "History",
        "sales_log": "Sales Log",
        "about": "About Account",
        "refer": "Refer & Earn",
        "how_buy": "How to Buy",
        "how_sell": "How to Sell",
        "how_recharge": "How to Recharge",
    },
    "ru": {
        "choose_language": (
            "<h2>🌐 Выберите язык</h2>"
            "<blockquote>✨ <b>Настройка интерфейса</b><br>"
            "Его можно изменить в любое время в разделе <b>Ещё → Настройки</b>.</blockquote>"
        ),
        "choose_currency": (
            "<h2>💱 Выберите валюту</h2>"
            "<blockquote>💰 <b>Отображение цен и баланса</b><br>"
            "Все цены и баланс кошелька будут показаны в выбранной валюте.</blockquote>"
        ),
        "saved": "✅ Настройки сохранены.",
        "welcome": (
            f"<h2>{TG_EMOJI} TGA Store | API</h2>"
            "<blockquote>👋 <b>Добро пожаловать, {name}!</b></blockquote>"
            f"{FAST_BUYING_TAGLINE}"
            "<blockquote>📛 <b>Ваш ID:</b> <code>{user_id}</code><br>"
            "💰 <b>Баланс:</b> <code>{balance}</code></blockquote>"
            "<p>✨ <i>Выберите нужную услугу ниже:</i></p>"
        ),
        "buy_tg": "Купить Telegram",
        "buy_wa": "Купить WhatsApp",
        "recharge": "Пополнить",
        "account": "Аккаунт",
        "smm": "SMM услуги",
        "store": "Магазин",
        "api_docs": "API Docs",
        "more": "Ещё",
        "support": "Поддержка",
        "settings": "Настройки",
        "back": "Назад",
        "language": "Язык",
        "currency": "Валюта",
        "coming_soon": (
            f"<h2>{API_EMOJI} Документация API</h2>"
            "<blockquote>🚀 <b>Скоро</b> 🫠<br>"
            "Вы сможете использовать <b>TGA Store API</b> для создания собственного бота и приложений.</blockquote>"
        ),
        "settings_title": (
            "<h2>⚙️ Настройки</h2>"
            "<blockquote>🌐 <b>Язык:</b> <code>{language}</code><br>"
            "💱 <b>Валюта:</b> <code>{currency}</code></blockquote>"
            "<p>✨ <i>Персонализируйте интерфейс TGA Store | API:</i></p>"
        ),
        "more_title": (
            "<h2>➕ Дополнительно</h2>"
            "<blockquote>💼 <b>Кошелёк, история и бонусы</b><br>"
            "Переводы баланса, промокоды, история покупок и реферальная программа.</blockquote>"
        ),
        "balance": "Баланс",
        "transfer": "Перевод",
        "redeem": "Промокод",
        "history": "История",
        "sales_log": "Продажи",
        "about": "Об аккаунте",
        "refer": "Пригласить",
        "how_buy": "Как купить",
        "how_sell": "Как продать",
        "how_recharge": "Как пополнить",
    },
    "ar": {
        "choose_language": (
            "<h2>🌐 اختر لغتك</h2>"
            "<blockquote>✨ <b>تخصيص الواجهة</b><br>"
            "يمكنك تغيير اللغة لاحقًا من <b>المزيد ← الإعدادات</b>.</blockquote>"
        ),
        "choose_currency": (
            "<h2>💱 اختر العملة</h2>"
            "<blockquote>💰 <b>عرض الأسعار والرصيد</b><br>"
            "ستظهر جميع الأسعار ورصيد المحفظة بهذه العملة.</blockquote>"
        ),
        "saved": "✅ تم حفظ الإعدادات.",
        "welcome": (
            f"<h2>{TG_EMOJI} TGA Store | API</h2>"
            "<blockquote>👋 <b>مرحبًا، {name}!</b></blockquote>"
            f"{FAST_BUYING_TAGLINE}"
            "<blockquote>📛 <b>معرفك:</b> <code>{user_id}</code><br>"
            "💰 <b>الرصيد:</b> <code>{balance}</code></blockquote>"
            "<p>✨ <i>اختر خدمة من القائمة أدناه:</i></p>"
        ),
        "buy_tg": "شراء حساب Telegram",
        "buy_wa": "شراء حساب WhatsApp",
        "recharge": "شحن الرصيد",
        "account": "الحساب",
        "smm": "خدمات التواصل",
        "store": "المتجر",
        "api_docs": "توثيق API",
        "more": "المزيد",
        "support": "الدعم",
        "settings": "الإعدادات",
        "back": "رجوع",
        "language": "اللغة",
        "currency": "العملة",
        "coming_soon": (
            f"<h2>{API_EMOJI} توثيق API</h2>"
            "<blockquote>🚀 <b>قريبًا</b> 🫠<br>"
            "ستتمكن قريبًا من استخدام <b>TGA Store API</b> لإنشاء بوت البيع الخاص بك.</blockquote>"
        ),
        "settings_title": (
            "<h2>⚙️ الإعدادات</h2>"
            "<blockquote>🌐 <b>اللغة:</b> <code>{language}</code><br>"
            "💱 <b>العملة:</b> <code>{currency}</code></blockquote>"
            "<p>✨ <i>خصص تجربتك في TGA Store | API:</i></p>"
        ),
        "more_title": (
            "<h2>➕ المزيد من الأدوات</h2>"
            "<blockquote>💼 <b>المحفظة والسجل والمكافآت</b><br>"
            "تحويل الرصيد، الأكواد الترويجية، سجل الطلبات، وبرنامج الإحالة.</blockquote>"
        ),
        "balance": "الرصيد",
        "transfer": "تحويل الرصيد",
        "redeem": "استرداد",
        "history": "السجل",
        "sales_log": "سجل المبيعات",
        "about": "عن الحساب",
        "refer": "ادعُ واربح",
        "how_buy": "طريقة الشراء",
        "how_sell": "طريقة البيع",
        "how_recharge": "طريقة الشحن",
    },
    "zh": {
        "choose_language": (
            "<h2>🌐 选择语言</h2>"
            "<blockquote>✨ <b>界面语言设置</b><br>"
            "以后随时可在 <b>更多 → 设置</b> 中更改。</blockquote>"
        ),
        "choose_currency": (
            "<h2>💱 选择显示货币</h2>"
            "<blockquote>💰 <b>价格与余额显示</b><br>"
            "所有商品价格和钱包余额将以此货币显示。</blockquote>"
        ),
        "saved": "✅ 设置已保存。",
        "welcome": (
            f"<h2>{TG_EMOJI} TGA Store | API</h2>"
            "<blockquote>👋 <b>欢迎，{name}！</b></blockquote>"
            f"{FAST_BUYING_TAGLINE}"
            "<blockquote>📛 <b>用户 ID：</b><code>{user_id}</code><br>"
            "💰 <b>钱包余额：</b><code>{balance}</code></blockquote>"
            "<p>✨ <i>请在下方选择需要的服务：</i></p>"
        ),
        "buy_tg": "购买 Telegram 账户",
        "buy_wa": "购买 WhatsApp 账户",
        "recharge": "充值",
        "account": "账户",
        "smm": "社交媒体服务",
        "store": "商店",
        "api_docs": "API 文档",
        "more": "更多",
        "support": "客服",
        "settings": "设置",
        "back": "返回",
        "language": "语言",
        "currency": "货币",
        "coming_soon": (
            f"<h2>{API_EMOJI} API 开发者文档</h2>"
            "<blockquote>🚀 <b>即将推出</b> 🫠<br>"
            "您很快即可使用 <b>TGA Store API</b> 构建自己的自动销售机器人与应用。</blockquote>"
        ),
        "settings_title": (
            "<h2>⚙️ 偏好设置</h2>"
            "<blockquote>🌐 <b>语言：</b><code>{language}</code><br>"
            "💱 <b>货币：</b><code>{currency}</code></blockquote>"
            "<p>✨ <i>个性化您的 TGA Store | API 体验：</i></p>"
        ),
        "more_title": (
            "<h2>➕ 更多功能</h2>"
            "<blockquote>💼 <b>钱包、记录与奖励中心</b><br>"
            "余额转账、兑换码、购买历史及推广返利一站式管理。</blockquote>"
        ),
        "balance": "余额",
        "transfer": "转账",
        "redeem": "兑换",
        "history": "历史",
        "sales_log": "销售记录",
        "about": "账户详情",
        "refer": "邀请赚钱",
        "how_buy": "购买指南",
        "how_sell": "出售指南",
        "how_recharge": "充值指南",
    },
    "id": {
        "choose_language": (
            "<h2>🌐 Pilih Bahasa</h2>"
            "<blockquote>✨ <b>Pengaturan Bahasa</b><br>"
            "Anda dapat mengubahnya kapan saja di <b>Lainnya → Pengaturan</b>.</blockquote>"
        ),
        "choose_currency": (
            "<h2>💱 Pilih Mata Uang</h2>"
            "<blockquote>💰 <b>Tampilan Harga &amp; Saldo</b><br>"
            "Semua harga layanan dan saldo dompet akan ditampilkan dalam mata uang ini.</blockquote>"
        ),
        "saved": "✅ Preferensi berhasil disimpan.",
        "welcome": (
            f"<h2>{TG_EMOJI} TGA Store | API</h2>"
            "<blockquote>👋 <b>Selamat datang, {name}!</b></blockquote>"
            f"{FAST_BUYING_TAGLINE}"
            "<blockquote>📛 <b>ID Anda:</b> <code>{user_id}</code><br>"
            "💰 <b>Saldo Dompet:</b> <code>{balance}</code></blockquote>"
            "<p>✨ <i>Pilih layanan di bawah untuk memulai:</i></p>"
        ),
        "buy_tg": "Beli Akun Telegram",
        "buy_wa": "Beli Akun WhatsApp",
        "recharge": "Isi Saldo",
        "account": "Akun",
        "smm": "Layanan Media Sosial",
        "store": "Toko",
        "api_docs": "Dokumentasi API",
        "more": "Lainnya",
        "support": "Dukungan",
        "settings": "Pengaturan",
        "back": "Kembali",
        "language": "Bahasa",
        "currency": "Mata Uang",
        "coming_soon": (
            f"<h2>{API_EMOJI} Dokumentasi Developer API</h2>"
            "<blockquote>🚀 <b>Segera Hadir</b> 🫠<br>"
            "Anda segera dapat menggunakan <b>TGA Store API</b> untuk membangun bot penjualan dan aplikasi sendiri.</blockquote>"
        ),
        "settings_title": (
            "<h2>⚙️ Pengaturan</h2>"
            "<blockquote>🌐 <b>Bahasa:</b> <code>{language}</code><br>"
            "💱 <b>Mata Uang:</b> <code>{currency}</code></blockquote>"
            "<p>✨ <i>Sesuaikan pengalaman TGA Store | API Anda:</i></p>"
        ),
        "more_title": (
            "<h2>➕ Menu Lainnya</h2>"
            "<blockquote>💼 <b>Dompet, Riwayat &amp; Hadiah</b><br>"
            "Kelola transfer saldo, kode promo, riwayat pesanan, dan komisi referral.</blockquote>"
        ),
        "balance": "Saldo",
        "transfer": "Transfer Saldo",
        "redeem": "Tukarkan",
        "history": "Riwayat",
        "sales_log": "Log Penjualan",
        "about": "Tentang Akun",
        "refer": "Undang & Dapatkan",
        "how_buy": "Cara Membeli",
        "how_sell": "Cara Menjual",
        "how_recharge": "Cara Isi Saldo",
    },
}

# =============== Read & Generate Session (More menu) =================
# Same five languages as the rest of the interface. ``{code}``, ``{phone}``,
# ``{reason}`` … are filled by ``session_tools``. The word is always "Code",
# never "OTP", in every language.
SESSION_TEXT = {
    "en": {
        "sess_menu_btn": "Read & Generate Session",
        "sess_title": (
            "<h2>🔐 Read &amp; Generate Session</h2>"
            "<blockquote>📥 <b>Read Code</b> — send a session and get the newest "
            "<b>Code</b> of that account.<br>"
            "📤 <b>Generate Session</b> — give your number and get "
            "<b>StringSession</b>, <b>.session</b> and <b>.zip</b>.</blockquote>"
            "<blockquote>🔒 <i>Your session is used only for this request. "
            "Nothing is saved and nothing is shared.</i></blockquote>"
        ),
        "sess_read_btn": "Read Code",
        "sess_gen_btn": "Generate Session",
        "sess_tools_btn": "Session Tools",
        "sess_more_btn": "More",
        "sess_read_prompt": (
            "<h2>📥 Read Code</h2>"
            "<blockquote>Send the account session in any shape:<br>"
            "• <b>StringSession</b> — paste the whole string<br>"
            "• <b>.session</b> file<br>"
            "• <b>.zip</b> that has a <b>.session</b> inside<br>"
            "• <b>.txt</b> with the StringSession inside</blockquote>"
            "<p>👇 <i>One session per message.</i></p>"
        ),
        "sess_code_title": (
            "<h2>✅ Code Received</h2>"
            "<blockquote>🔑 <b>Code:</b> <code>{code}</code>{when}</blockquote>"
            "<p>👇 <i>Use it to log in now — never share it with anyone.</i></p>"
        ),
        "sess_code_when": "<br>🕒 <b>Received:</b> <code>{when}</code>",
        "sess_copy_code": "Copy Code",
        "sess_read_again": "Read Again",
        "sess_no_code": (
            "<h2>⌛ No Code Yet</h2>"
            "<blockquote>💬 {reason}<br>"
            "🔁 Request a new login Code in the Telegram app, then tap "
            "<b>Read Again</b>.</blockquote>"
        ),
        "sess_read_error": (
            "<h2>❌ Session Not Read</h2>"
            "<blockquote>💬 {reason}<br>"
            "📄 Send it again: StringSession, <b>.session</b>, <b>.zip</b> "
            "or <b>.txt</b>.</blockquote>"
        ),
        "sess_reason_unauthorized": "This session is no longer logged in.",
        "sess_reason_empty": "The service chat has no Code for this account yet.",
        "sess_reason_timeout": "Telegram did not answer in time.",
        "sess_reason_generic": "The session could not be read.",
        "sess_phone_prompt": (
            "<h2>📤 Generate Session</h2>"
            "<blockquote>📱 Send the phone number of the account with the "
            "country code.<br>Example: <code>+919876543210</code></blockquote>"
            "<p>👇 <i>Telegram will send a login Code to that account.</i></p>"
        ),
        "sess_phone_bad": (
            "<h2>❌ Wrong Number</h2>"
            "<blockquote>💬 Send it with the country code, for example "
            "<code>+919876543210</code>.</blockquote>"
        ),
        "sess_code_prompt": (
            "<h2>🔑 Enter The Code</h2>"
            "<blockquote>📱 <b>Number:</b> <code>{phone}</code><br>"
            "💬 Send the login <b>Code</b> that Telegram sent you.</blockquote>"
            "<p>👇 <i>Digits only, for example <code>12345</code>.</i></p>"
        ),
        "sess_code_bad": (
            "<h2>❌ Wrong Code</h2>"
            "<blockquote>💬 That Code is not correct. Send the newest one.</blockquote>"
        ),
        "sess_pass_prompt": (
            "<h2>🔐 Two-Step Password</h2>"
            "<blockquote>This account has two-step verification.<br>"
            "💬 Send the two-step password to finish.</blockquote>"
            "<p>👇 <i>Your message is deleted right after it is used.</i></p>"
        ),
        "sess_pass_bad": (
            "<h2>❌ Wrong Password</h2>"
            "<blockquote>💬 That password is not correct. Send it again.</blockquote>"
        ),
        "sess_done": (
            "<h2>✅ Session Generated</h2>"
            "<blockquote>📱 <b>Number:</b> <code>{phone}</code><br>"
            "👤 <b>Name:</b> {name}<br>"
            "🔗 <b>Username:</b> {username}<br>"
            "🆔 <b>User ID:</b> <code>{userid}</code></blockquote>"
            "<blockquote>📄 <b>session.txt</b> — StringSession<br>"
            "🗂 <b>.session</b> — Telethon session file<br>"
            "📦 <b>.zip</b> — both files together</blockquote>"
            "<p>⚠️ <i>Keep these files private. Anyone who has them can use "
            "the account.</i></p>"
        ),
        "sess_string_msg": (
            "<blockquote>📄 <b>StringSession</b><br><code>{string}</code></blockquote>"
            "<p>⚠️ <i>Anyone with this string can use the account.</i></p>"
        ),
        "sess_cap_txt": "StringSession (text file)",
        "sess_cap_session": "Telethon .session file",
        "sess_cap_zip": ".session + .txt in one zip",
        "sess_gen_again": "Generate Another",
        "sess_gen_failed": (
            "<h2>❌ Session Not Generated</h2>"
            "<blockquote>💬 Telegram refused this login. Start again.</blockquote>"
        ),
        "sess_busy": (
            "<h2>🛠 Service Unavailable</h2>"
            "<blockquote>💬 Session tools are temporarily unavailable. "
            "Please try again later.</blockquote>"
        ),
        "sess_expired": (
            "<h2>⌛ Request Expired</h2>"
            "<blockquote>💬 Start the tool again from the menu.</blockquote>"
        ),
        "sess_file_bad": (
            "<h2>❌ No Session In File</h2>"
            "<blockquote>💬 Send a <b>.session</b> file, a <b>.zip</b> with a "
            "session inside, or a <b>.txt</b> with the StringSession.</blockquote>"
        ),
        "sess_file_big": (
            "<h2>❌ File Too Big</h2>"
            "<blockquote>💬 Send a session file under 4 MB.</blockquote>"
        ),
        "sess_text_bad": (
            "<h2>❌ Empty Session</h2>"
            "<blockquote>💬 Send the session as text or as a file.</blockquote>"
        ),
        "sess_cancelled": "Cancelled",
    },
    "ru": {
        "sess_menu_btn": "Чтение и создание сессии",
        "sess_title": (
            "<h2>🔐 Чтение и создание сессии</h2>"
            "<blockquote>📥 <b>Прочитать код</b> — отправьте сессию и получите "
            "новейший <b>код</b> этого аккаунта.<br>"
            "📤 <b>Создать сессию</b> — укажите номер и получите "
            "<b>StringSession</b>, <b>.session</b> и <b>.zip</b>.</blockquote>"
            "<blockquote>🔒 <i>Сессия используется только для этого запроса. "
            "Ничего не сохраняется и не передаётся.</i></blockquote>"
        ),
        "sess_read_btn": "Прочитать код",
        "sess_gen_btn": "Создать сессию",
        "sess_tools_btn": "Сессии",
        "sess_more_btn": "Ещё",
        "sess_read_prompt": (
            "<h2>📥 Прочитать код</h2>"
            "<blockquote>Отправьте сессию аккаунта в любом виде:<br>"
            "• <b>StringSession</b> — вставьте строку целиком<br>"
            "• файл <b>.session</b><br>"
            "• <b>.zip</b> с файлом <b>.session</b> внутри<br>"
            "• <b>.txt</b> со StringSession внутри</blockquote>"
            "<p>👇 <i>Одна сессия за сообщение.</i></p>"
        ),
        "sess_code_title": (
            "<h2>✅ Код получен</h2>"
            "<blockquote>🔑 <b>Код:</b> <code>{code}</code>{when}</blockquote>"
            "<p>👇 <i>Войдите сейчас и никому не передавайте код.</i></p>"
        ),
        "sess_code_when": "<br>🕒 <b>Получен:</b> <code>{when}</code>",
        "sess_copy_code": "Копировать код",
        "sess_read_again": "Прочитать снова",
        "sess_no_code": (
            "<h2>⌛ Кода пока нет</h2>"
            "<blockquote>💬 {reason}<br>"
            "🔁 Запросите новый код в приложении Telegram и нажмите "
            "<b>Прочитать снова</b>.</blockquote>"
        ),
        "sess_read_error": (
            "<h2>❌ Сессия не прочитана</h2>"
            "<blockquote>💬 {reason}<br>"
            "📄 Отправьте снова: StringSession, <b>.session</b>, <b>.zip</b> "
            "или <b>.txt</b>.</blockquote>"
        ),
        "sess_reason_unauthorized": "Эта сессия больше не авторизована.",
        "sess_reason_empty": "У сервисного чата ещё нет кода для этого аккаунта.",
        "sess_reason_timeout": "Telegram не ответил вовремя.",
        "sess_reason_generic": "Не удалось прочитать сессию.",
        "sess_phone_prompt": (
            "<h2>📤 Создать сессию</h2>"
            "<blockquote>📱 Отправьте номер аккаунта с кодом страны.<br>"
            "Пример: <code>+919876543210</code></blockquote>"
            "<p>👇 <i>Telegram отправит код на этот аккаунт.</i></p>"
        ),
        "sess_phone_bad": (
            "<h2>❌ Неверный номер</h2>"
            "<blockquote>💬 Отправьте его с кодом страны, например "
            "<code>+919876543210</code>.</blockquote>"
        ),
        "sess_code_prompt": (
            "<h2>🔑 Введите код</h2>"
            "<blockquote>📱 <b>Номер:</b> <code>{phone}</code><br>"
            "💬 Отправьте <b>код</b> входа, который прислал Telegram.</blockquote>"
            "<p>👇 <i>Только цифры, например <code>12345</code>.</i></p>"
        ),
        "sess_code_bad": (
            "<h2>❌ Неверный код</h2>"
            "<blockquote>💬 Код не подходит. Отправьте новейший.</blockquote>"
        ),
        "sess_pass_prompt": (
            "<h2>🔐 Пароль двух шагов</h2>"
            "<blockquote>У аккаунта включена двухшаговая проверка.<br>"
            "💬 Отправьте пароль, чтобы завершить.</blockquote>"
            "<p>👇 <i>Сообщение удаляется сразу после использования.</i></p>"
        ),
        "sess_pass_bad": (
            "<h2>❌ Неверный пароль</h2>"
            "<blockquote>💬 Пароль не подходит. Отправьте снова.</blockquote>"
        ),
        "sess_done": (
            "<h2>✅ Сессия создана</h2>"
            "<blockquote>📱 <b>Номер:</b> <code>{phone}</code><br>"
            "👤 <b>Имя:</b> {name}<br>"
            "🔗 <b>Юзернейм:</b> {username}<br>"
            "🆔 <b>ID:</b> <code>{userid}</code></blockquote>"
            "<blockquote>📄 <b>session.txt</b> — StringSession<br>"
            "🗂 <b>.session</b> — файл сессии Telethon<br>"
            "📦 <b>.zip</b> — оба файла вместе</blockquote>"
            "<p>⚠️ <i>Храните файлы при себе. Любой с ними получит доступ "
            "к аккаунту.</i></p>"
        ),
        "sess_string_msg": (
            "<blockquote>📄 <b>StringSession</b><br><code>{string}</code></blockquote>"
            "<p>⚠️ <i>Любой с этой строкой получит доступ к аккаунту.</i></p>"
        ),
        "sess_cap_txt": "StringSession (текстовый файл)",
        "sess_cap_session": "Файл .session Telethon",
        "sess_cap_zip": ".session и .txt одним архивом",
        "sess_gen_again": "Создать ещё",
        "sess_gen_failed": (
            "<h2>❌ Сессия не создана</h2>"
            "<blockquote>💬 Telegram отклонил вход. Начните заново.</blockquote>"
        ),
        "sess_busy": (
            "<h2>🛠 Сервис недоступен</h2>"
            "<blockquote>💬 Инструменты сессий временно недоступны. "
            "Попробуйте позже.</blockquote>"
        ),
        "sess_expired": (
            "<h2>⌛ Запрос истёк</h2>"
            "<blockquote>💬 Запустите инструмент снова из меню.</blockquote>"
        ),
        "sess_file_bad": (
            "<h2>❌ В файле нет сессии</h2>"
            "<blockquote>💬 Отправьте файл <b>.session</b>, <b>.zip</b> с "
            "сессией внутри или <b>.txt</b> со StringSession.</blockquote>"
        ),
        "sess_file_big": (
            "<h2>❌ Файл слишком большой</h2>"
            "<blockquote>💬 Отправьте файл сессии меньше 4 МБ.</blockquote>"
        ),
        "sess_text_bad": (
            "<h2>❌ Пустая сессия</h2>"
            "<blockquote>💬 Отправьте сессию текстом или файлом.</blockquote>"
        ),
        "sess_cancelled": "Отменено",
    },
    "ar": {
        "sess_menu_btn": "قراءة وإنشاء الجلسة",
        "sess_title": (
            "<h2>🔐 قراءة وإنشاء الجلسة</h2>"
            "<blockquote>📥 <b>قراءة الرمز</b> — أرسل الجلسة واحصل على أحدث "
            "<b>رمز</b> لهذا الحساب.<br>"
            "📤 <b>إنشاء جلسة</b> — أرسل رقمك واحصل على "
            "<b>StringSession</b> و<b>.session</b> و<b>.zip</b>.</blockquote>"
            "<blockquote>🔒 <i>تُستخدم جلستك لهذا الطلب فقط. لا يتم حفظ أي شيء "
            "ولا مشاركته.</i></blockquote>"
        ),
        "sess_read_btn": "قراءة الرمز",
        "sess_gen_btn": "إنشاء جلسة",
        "sess_tools_btn": "أدوات الجلسة",
        "sess_more_btn": "المزيد",
        "sess_read_prompt": (
            "<h2>📥 قراءة الرمز</h2>"
            "<blockquote>أرسل جلسة الحساب بأي شكل:<br>"
            "• <b>StringSession</b> — الصق النص كاملاً<br>"
            "• ملف <b>.session</b><br>"
            "• <b>.zip</b> يحتوي على <b>.session</b> بداخله<br>"
            "• <b>.txt</b> يحتوي على StringSession</blockquote>"
            "<p>👇 <i>جلسة واحدة لكل رسالة.</i></p>"
        ),
        "sess_code_title": (
            "<h2>✅ تم استلام الرمز</h2>"
            "<blockquote>🔑 <b>الرمز:</b> <code>{code}</code>{when}</blockquote>"
            "<p>👇 <i>استخدمه الآن ولا تشاركه مع أي شخص.</i></p>"
        ),
        "sess_code_when": "<br>🕒 <b>وقت الاستلام:</b> <code>{when}</code>",
        "sess_copy_code": "نسخ الرمز",
        "sess_read_again": "قراءة مرة أخرى",
        "sess_no_code": (
            "<h2>⌛ لا يوجد رمز بعد</h2>"
            "<blockquote>💬 {reason}<br>"
            "🔁 اطلب رمزاً جديداً في تطبيق Telegram ثم اضغط "
            "<b>قراءة مرة أخرى</b>.</blockquote>"
        ),
        "sess_read_error": (
            "<h2>❌ لم تُقرأ الجلسة</h2>"
            "<blockquote>💬 {reason}<br>"
            "📄 أرسلها مرة أخرى: StringSession أو <b>.session</b> أو "
            "<b>.zip</b> أو <b>.txt</b>.</blockquote>"
        ),
        "sess_reason_unauthorized": "هذه الجلسة لم تعد مسجلة الدخول.",
        "sess_reason_empty": "لا يوجد رمز لهذا الحساب في محادثة الخدمة بعد.",
        "sess_reason_timeout": "لم يجب Telegram في الوقت المناسب.",
        "sess_reason_generic": "تعذر قراءة الجلسة.",
        "sess_phone_prompt": (
            "<h2>📤 إنشاء جلسة</h2>"
            "<blockquote>📱 أرسل رقم هاتف الحساب مع رمز الدولة.<br>"
            "مثال: <code>+919876543210</code></blockquote>"
            "<p>👇 <i>سيرسل Telegram رمزاً إلى هذا الحساب.</i></p>"
        ),
        "sess_phone_bad": (
            "<h2>❌ رقم غير صحيح</h2>"
            "<blockquote>💬 أرسله مع رمز الدولة، مثل "
            "<code>+919876543210</code>.</blockquote>"
        ),
        "sess_code_prompt": (
            "<h2>🔑 أدخل الرمز</h2>"
            "<blockquote>📱 <b>الرقم:</b> <code>{phone}</code><br>"
            "💬 أرسل <b>رمز</b> الدخول الذي أرسله Telegram.</blockquote>"
            "<p>👇 <i>الأرقام فقط، مثل <code>12345</code>.</i></p>"
        ),
        "sess_code_bad": (
            "<h2>❌ رمز غير صحيح</h2>"
            "<blockquote>💬 هذا الرمز غير صحيح. أرسل الأحدث.</blockquote>"
        ),
        "sess_pass_prompt": (
            "<h2>🔐 كلمة مرور الخطوتين</h2>"
            "<blockquote>هذا الحساب محمي بالتحقق بخطوتين.<br>"
            "💬 أرسل كلمة المرور لإكمال العملية.</blockquote>"
            "<p>👇 <i>تُحذف رسالتك فور استخدامها.</i></p>"
        ),
        "sess_pass_bad": (
            "<h2>❌ كلمة مرور خاطئة</h2>"
            "<blockquote>💬 كلمة المرور غير صحيحة. أرسلها مرة أخرى.</blockquote>"
        ),
        "sess_done": (
            "<h2>✅ تم إنشاء الجلسة</h2>"
            "<blockquote>📱 <b>الرقم:</b> <code>{phone}</code><br>"
            "👤 <b>الاسم:</b> {name}<br>"
            "🔗 <b>اسم المستخدم:</b> {username}<br>"
            "🆔 <b>معرف المستخدم:</b> <code>{userid}</code></blockquote>"
            "<blockquote>📄 <b>session.txt</b> — StringSession<br>"
            "🗂 <b>.session</b> — ملف جلسة Telethon<br>"
            "📦 <b>.zip</b> — الملفان معاً</blockquote>"
            "<p>⚠️ <i>احتفظ بهذه الملفات لنفسك. من يملكها يستطيع استخدام "
            "الحساب.</i></p>"
        ),
        "sess_string_msg": (
            "<blockquote>📄 <b>StringSession</b><br><code>{string}</code></blockquote>"
            "<p>⚠️ <i>من يملك هذا النص يستطيع استخدام الحساب.</i></p>"
        ),
        "sess_cap_txt": "StringSession (ملف نصي)",
        "sess_cap_session": "ملف .session من Telethon",
        "sess_cap_zip": ".session و .txt في ملف واحد",
        "sess_gen_again": "إنشاء أخرى",
        "sess_gen_failed": (
            "<h2>❌ لم تُنشأ الجلسة</h2>"
            "<blockquote>💬 رفض Telegram هذا الدخول. ابدأ من جديد.</blockquote>"
        ),
        "sess_busy": (
            "<h2>🛠 الخدمة غير متاحة</h2>"
            "<blockquote>💬 أدوات الجلسة غير متاحة مؤقتاً. حاول لاحقاً.</blockquote>"
        ),
        "sess_expired": (
            "<h2>⌛ انتهى الطلب</h2>"
            "<blockquote>💬 ابدأ الأداة من القائمة مرة أخرى.</blockquote>"
        ),
        "sess_file_bad": (
            "<h2>❌ لا توجد جلسة في الملف</h2>"
            "<blockquote>💬 أرسل ملف <b>.session</b> أو <b>.zip</b> يحتوي على "
            "جلسة أو <b>.txt</b> يحتوي على StringSession.</blockquote>"
        ),
        "sess_file_big": (
            "<h2>❌ الملف كبير جداً</h2>"
            "<blockquote>💬 أرسل ملف جلسة أقل من 4 ميغابايت.</blockquote>"
        ),
        "sess_text_bad": (
            "<h2>❌ جلسة فارغة</h2>"
            "<blockquote>💬 أرسل الجلسة كنص أو كملف.</blockquote>"
        ),
        "sess_cancelled": "تم الإلغاء",
    },
    "zh": {
        "sess_menu_btn": "读取与生成会话",
        "sess_title": (
            "<h2>🔐 读取与生成会话</h2>"
            "<blockquote>📥 <b>读取验证码</b> — 发送会话，获取该账号最新的"
            "<b>验证码</b>。<br>"
            "📤 <b>生成会话</b> — 输入号码，获取 <b>StringSession</b>、"
            "<b>.session</b> 和 <b>.zip</b>。</blockquote>"
            "<blockquote>🔒 <i>会话仅用于本次请求，不会保存，也不会分享。</i></blockquote>"
        ),
        "sess_read_btn": "读取验证码",
        "sess_gen_btn": "生成会话",
        "sess_tools_btn": "会话工具",
        "sess_more_btn": "更多",
        "sess_read_prompt": (
            "<h2>📥 读取验证码</h2>"
            "<blockquote>以任意形式发送账号会话：<br>"
            "• <b>StringSession</b> — 粘贴完整字符串<br>"
            "• <b>.session</b> 文件<br>"
            "• 内含 <b>.session</b> 的 <b>.zip</b><br>"
            "• 内含 StringSession 的 <b>.txt</b></blockquote>"
            "<p>👇 <i>每条消息一个会话。</i></p>"
        ),
        "sess_code_title": (
            "<h2>✅ 已收到验证码</h2>"
            "<blockquote>🔑 <b>验证码：</b> <code>{code}</code>{when}</blockquote>"
            "<p>👇 <i>请立即登录，不要分享给任何人。</i></p>"
        ),
        "sess_code_when": "<br>🕒 <b>接收时间：</b> <code>{when}</code>",
        "sess_copy_code": "复制验证码",
        "sess_read_again": "再次读取",
        "sess_no_code": (
            "<h2>⌛ 暂无验证码</h2>"
            "<blockquote>💬 {reason}<br>"
            "🔁 在 Telegram 应用中请求新的登录验证码，然后点按"
            "<b>再次读取</b>。</blockquote>"
        ),
        "sess_read_error": (
            "<h2>❌ 无法读取会话</h2>"
            "<blockquote>💬 {reason}<br>"
            "📄 请重新发送：StringSession、<b>.session</b>、<b>.zip</b> "
            "或 <b>.txt</b>。</blockquote>"
        ),
        "sess_reason_unauthorized": "该会话已失效。",
        "sess_reason_empty": "服务聊天中还没有该账号的验证码。",
        "sess_reason_timeout": "Telegram 没有及时响应。",
        "sess_reason_generic": "无法读取该会话。",
        "sess_phone_prompt": (
            "<h2>📤 生成会话</h2>"
            "<blockquote>📱 发送带国家代码的账号手机号。<br>"
            "示例：<code>+919876543210</code></blockquote>"
            "<p>👇 <i>Telegram 会向该账号发送登录验证码。</i></p>"
        ),
        "sess_phone_bad": (
            "<h2>❌ 号码有误</h2>"
            "<blockquote>💬 请带国家代码发送，例如 "
            "<code>+919876543210</code>。</blockquote>"
        ),
        "sess_code_prompt": (
            "<h2>🔑 输入验证码</h2>"
            "<blockquote>📱 <b>号码：</b> <code>{phone}</code><br>"
            "💬 发送 Telegram 发给你的登录<b>验证码</b>。</blockquote>"
            "<p>👇 <i>仅数字，例如 <code>12345</code>。</i></p>"
        ),
        "sess_code_bad": (
            "<h2>❌ 验证码错误</h2>"
            "<blockquote>💬 该验证码不正确，请发送最新的。</blockquote>"
        ),
        "sess_pass_prompt": (
            "<h2>🔐 两步验证密码</h2>"
            "<blockquote>该账号开启了两步验证。<br>"
            "💬 发送密码以完成。</blockquote>"
            "<p>👇 <i>你的消息使用后会被立即删除。</i></p>"
        ),
        "sess_pass_bad": (
            "<h2>❌ 密码错误</h2>"
            "<blockquote>💬 该密码不正确，请重新发送。</blockquote>"
        ),
        "sess_done": (
            "<h2>✅ 会话已生成</h2>"
            "<blockquote>📱 <b>号码：</b> <code>{phone}</code><br>"
            "👤 <b>名称：</b> {name}<br>"
            "🔗 <b>用户名：</b> {username}<br>"
            "🆔 <b>用户 ID：</b> <code>{userid}</code></blockquote>"
            "<blockquote>📄 <b>session.txt</b> — StringSession<br>"
            "🗂 <b>.session</b> — Telethon 会话文件<br>"
            "📦 <b>.zip</b> — 两个文件打包</blockquote>"
            "<p>⚠️ <i>请妥善保管。任何拿到这些文件的人都能使用该账号。</i></p>"
        ),
        "sess_string_msg": (
            "<blockquote>📄 <b>StringSession</b><br><code>{string}</code></blockquote>"
            "<p>⚠️ <i>任何拿到该字符串的人都能使用该账号。</i></p>"
        ),
        "sess_cap_txt": "StringSession（文本文件）",
        "sess_cap_session": "Telethon .session 文件",
        "sess_cap_zip": ".session 与 .txt 打包",
        "sess_gen_again": "再生成一个",
        "sess_gen_failed": (
            "<h2>❌ 会话未生成</h2>"
            "<blockquote>💬 Telegram 拒绝了本次登录，请重新开始。</blockquote>"
        ),
        "sess_busy": (
            "<h2>🛠 服务不可用</h2>"
            "<blockquote>💬 会话工具暂时不可用，请稍后再试。</blockquote>"
        ),
        "sess_expired": (
            "<h2>⌛ 请求已过期</h2>"
            "<blockquote>💬 请从菜单重新开始。</blockquote>"
        ),
        "sess_file_bad": (
            "<h2>❌ 文件中没有会话</h2>"
            "<blockquote>💬 请发送 <b>.session</b> 文件、内含会话的 "
            "<b>.zip</b>，或含 StringSession 的 <b>.txt</b>。</blockquote>"
        ),
        "sess_file_big": (
            "<h2>❌ 文件太大</h2>"
            "<blockquote>💬 请发送小于 4 MB 的会话文件。</blockquote>"
        ),
        "sess_text_bad": (
            "<h2>❌ 会话为空</h2>"
            "<blockquote>💬 请以文本或文件形式发送会话。</blockquote>"
        ),
        "sess_cancelled": "已取消",
    },
    "id": {
        "sess_menu_btn": "Baca & Buat Sesi",
        "sess_title": (
            "<h2>🔐 Baca &amp; Buat Sesi</h2>"
            "<blockquote>📥 <b>Baca Kode</b> — kirim sesi dan dapatkan "
            "<b>Kode</b> terbaru akun itu.<br>"
            "📤 <b>Buat Sesi</b> — kirim nomor dan dapatkan "
            "<b>StringSession</b>, <b>.session</b> dan <b>.zip</b>.</blockquote>"
            "<blockquote>🔒 <i>Sesi hanya dipakai untuk permintaan ini. "
            "Tidak disimpan dan tidak dibagikan.</i></blockquote>"
        ),
        "sess_read_btn": "Baca Kode",
        "sess_gen_btn": "Buat Sesi",
        "sess_tools_btn": "Alat Sesi",
        "sess_more_btn": "Lainnya",
        "sess_read_prompt": (
            "<h2>📥 Baca Kode</h2>"
            "<blockquote>Kirim sesi akun dalam bentuk apa pun:<br>"
            "• <b>StringSession</b> — tempel seluruh teksnya<br>"
            "• file <b>.session</b><br>"
            "• <b>.zip</b> yang berisi <b>.session</b><br>"
            "• <b>.txt</b> yang berisi StringSession</blockquote>"
            "<p>👇 <i>Satu sesi per pesan.</i></p>"
        ),
        "sess_code_title": (
            "<h2>✅ Kode Diterima</h2>"
            "<blockquote>🔑 <b>Kode:</b> <code>{code}</code>{when}</blockquote>"
            "<p>👇 <i>Pakai sekarang untuk masuk — jangan bagikan.</i></p>"
        ),
        "sess_code_when": "<br>🕒 <b>Diterima:</b> <code>{when}</code>",
        "sess_copy_code": "Salin Kode",
        "sess_read_again": "Baca Lagi",
        "sess_no_code": (
            "<h2>⌛ Belum Ada Kode</h2>"
            "<blockquote>💬 {reason}<br>"
            "🔁 Minta Kode masuk baru di aplikasi Telegram, lalu tekan "
            "<b>Baca Lagi</b>.</blockquote>"
        ),
        "sess_read_error": (
            "<h2>❌ Sesi Tidak Terbaca</h2>"
            "<blockquote>💬 {reason}<br>"
            "📄 Kirim lagi: StringSession, <b>.session</b>, <b>.zip</b> "
            "atau <b>.txt</b>.</blockquote>"
        ),
        "sess_reason_unauthorized": "Sesi ini sudah tidak masuk.",
        "sess_reason_empty": "Belum ada Kode untuk akun ini di chat layanan.",
        "sess_reason_timeout": "Telegram tidak menjawab tepat waktu.",
        "sess_reason_generic": "Sesi tidak dapat dibaca.",
        "sess_phone_prompt": (
            "<h2>📤 Buat Sesi</h2>"
            "<blockquote>📱 Kirim nomor akun dengan kode negara.<br>"
            "Contoh: <code>+919876543210</code></blockquote>"
            "<p>👇 <i>Telegram akan mengirim Kode ke akun itu.</i></p>"
        ),
        "sess_phone_bad": (
            "<h2>❌ Nomor Salah</h2>"
            "<blockquote>💬 Kirim dengan kode negara, misalnya "
            "<code>+919876543210</code>.</blockquote>"
        ),
        "sess_code_prompt": (
            "<h2>🔑 Masukkan Kode</h2>"
            "<blockquote>📱 <b>Nomor:</b> <code>{phone}</code><br>"
            "💬 Kirim <b>Kode</b> masuk yang dikirim Telegram.</blockquote>"
            "<p>👇 <i>Hanya angka, misalnya <code>12345</code>.</i></p>"
        ),
        "sess_code_bad": (
            "<h2>❌ Kode Salah</h2>"
            "<blockquote>💬 Kode itu tidak benar. Kirim yang terbaru.</blockquote>"
        ),
        "sess_pass_prompt": (
            "<h2>🔐 Sandi Dua Langkah</h2>"
            "<blockquote>Akun ini memakai verifikasi dua langkah.<br>"
            "💬 Kirim sandinya untuk menyelesaikan.</blockquote>"
            "<p>👇 <i>Pesanmu dihapus langsung setelah dipakai.</i></p>"
        ),
        "sess_pass_bad": (
            "<h2>❌ Sandi Salah</h2>"
            "<blockquote>💬 Sandi itu tidak benar. Kirim lagi.</blockquote>"
        ),
        "sess_done": (
            "<h2>✅ Sesi Dibuat</h2>"
            "<blockquote>📱 <b>Nomor:</b> <code>{phone}</code><br>"
            "👤 <b>Nama:</b> {name}<br>"
            "🔗 <b>Username:</b> {username}<br>"
            "🆔 <b>ID Pengguna:</b> <code>{userid}</code></blockquote>"
            "<blockquote>📄 <b>session.txt</b> — StringSession<br>"
            "🗂 <b>.session</b> — file sesi Telethon<br>"
            "📦 <b>.zip</b> — kedua file sekaligus</blockquote>"
            "<p>⚠️ <i>Simpan file ini sendiri. Siapa pun yang memilikinya "
            "bisa memakai akun.</i></p>"
        ),
        "sess_string_msg": (
            "<blockquote>📄 <b>StringSession</b><br><code>{string}</code></blockquote>"
            "<p>⚠️ <i>Siapa pun dengan teks ini bisa memakai akun.</i></p>"
        ),
        "sess_cap_txt": "StringSession (file teks)",
        "sess_cap_session": "File .session Telethon",
        "sess_cap_zip": ".session + .txt dalam satu zip",
        "sess_gen_again": "Buat Lagi",
        "sess_gen_failed": (
            "<h2>❌ Sesi Tidak Dibuat</h2>"
            "<blockquote>💬 Telegram menolak login ini. Mulai lagi.</blockquote>"
        ),
        "sess_busy": (
            "<h2>🛠 Layanan Tidak Tersedia</h2>"
            "<blockquote>💬 Alat sesi sementara tidak tersedia. "
            "Coba lagi nanti.</blockquote>"
        ),
        "sess_expired": (
            "<h2>⌛ Permintaan Kedaluwarsa</h2>"
            "<blockquote>💬 Mulai alat ini lagi dari menu.</blockquote>"
        ),
        "sess_file_bad": (
            "<h2>❌ Tidak Ada Sesi Di File</h2>"
            "<blockquote>💬 Kirim file <b>.session</b>, <b>.zip</b> berisi "
            "sesi, atau <b>.txt</b> berisi StringSession.</blockquote>"
        ),
        "sess_file_big": (
            "<h2>❌ File Terlalu Besar</h2>"
            "<blockquote>💬 Kirim file sesi di bawah 4 MB.</blockquote>"
        ),
        "sess_text_bad": (
            "<h2>❌ Sesi Kosong</h2>"
            "<blockquote>💬 Kirim sesi sebagai teks atau file.</blockquote>"
        ),
        "sess_cancelled": "Dibatalkan",
    },
}


# =============== Manage Devices (inside Read & Generate Session) ==========
# The user must see *which* device is logged in to the account — name, app,
# platform, country and when it was last active — and be able to remove one.
# One Premium emoji per place; the account is always identified by number, name
# and username.
SESSION_DEVICE_TEXT = {
    "en": {
        "sess_dev_btn": "Manage Devices",
        "sess_dev_title": (
            "<h2>📱 Manage Devices</h2>"
            "<blockquote>📱 <b>Number:</b> <code>{phone}</code><br>"
            "👤 <b>Name:</b> {name}<br>"
            "🔗 <b>Username:</b> {username}</blockquote>"
            "<p>👇 <i>{count} device(s) are logged in to this account.</i></p>"
        ),
        "sess_dev_current": "This device",
        "sess_dev_active_now": "active now",
        "sess_dev_none": (
            "<h2>📱 No Device</h2>"
            "<blockquote>💬 No active device was found for this account.</blockquote>"
        ),
        "sess_dev_kick_btn": "Remove",
        "sess_dev_kicked": (
            "<h2>✅ Device Removed</h2>"
            "<blockquote>💬 The device was logged out of the account.</blockquote>"
        ),
        "sess_dev_kick_fail": (
            "<h2>❌ Device Not Removed</h2>"
            "<blockquote>💬 That device could not be removed. Try again.</blockquote>"
        ),
        "sess_dev_unknown": "Unknown device",
        "sess_dev_refresh": "Refresh",
    },
    "ru": {
        "sess_dev_btn": "Устройства",
        "sess_dev_title": (
            "<h2>📱 Устройства</h2>"
            "<blockquote>📱 <b>Номер:</b> <code>{phone}</code><br>"
            "👤 <b>Имя:</b> {name}<br>"
            "🔗 <b>Юзернейм:</b> {username}</blockquote>"
            "<p>👇 <i>В этом аккаунте устройств: {count}.</i></p>"
        ),
        "sess_dev_current": "Это устройство",
        "sess_dev_active_now": "активно сейчас",
        "sess_dev_none": (
            "<h2>📱 Устройств нет</h2>"
            "<blockquote>💬 Для этого аккаунта активных устройств не найдено.</blockquote>"
        ),
        "sess_dev_kick_btn": "Удалить",
        "sess_dev_kicked": (
            "<h2>✅ Устройство удалено</h2>"
            "<blockquote>💬 Устройство вышло из аккаунта.</blockquote>"
        ),
        "sess_dev_kick_fail": (
            "<h2>❌ Устройство не удалено</h2>"
            "<blockquote>💬 Не удалось удалить устройство. Попробуйте снова.</blockquote>"
        ),
        "sess_dev_unknown": "Неизвестное устройство",
        "sess_dev_refresh": "Обновить",
    },
    "ar": {
        "sess_dev_btn": "إدارة الأجهزة",
        "sess_dev_title": (
            "<h2>📱 إدارة الأجهزة</h2>"
            "<blockquote>📱 <b>الرقم:</b> <code>{phone}</code><br>"
            "👤 <b>الاسم:</b> {name}<br>"
            "🔗 <b>اسم المستخدم:</b> {username}</blockquote>"
            "<p>👇 <i>عدد الأجهزة المسجلة في هذا الحساب: {count}.</i></p>"
        ),
        "sess_dev_current": "هذا الجهاز",
        "sess_dev_active_now": "نشط الآن",
        "sess_dev_none": (
            "<h2>📱 لا يوجد جهاز</h2>"
            "<blockquote>💬 لم يتم العثور على جهاز نشط لهذا الحساب.</blockquote>"
        ),
        "sess_dev_kick_btn": "إزالة",
        "sess_dev_kicked": (
            "<h2>✅ تمت إزالة الجهاز</h2>"
            "<blockquote>💬 تم تسجيل خروج الجهاز من الحساب.</blockquote>"
        ),
        "sess_dev_kick_fail": (
            "<h2>❌ لم تتم الإزالة</h2>"
            "<blockquote>💬 تعذرت إزالة الجهاز. حاول مرة أخرى.</blockquote>"
        ),
        "sess_dev_unknown": "جهاز غير معروف",
        "sess_dev_refresh": "تحديث",
    },
    "zh": {
        "sess_dev_btn": "管理设备",
        "sess_dev_title": (
            "<h2>📱 管理设备</h2>"
            "<blockquote>📱 <b>号码：</b> <code>{phone}</code><br>"
            "👤 <b>名称：</b> {name}<br>"
            "🔗 <b>用户名：</b> {username}</blockquote>"
            "<p>👇 <i>该账号共有 {count} 台设备登录。</i></p>"
        ),
        "sess_dev_current": "本设备",
        "sess_dev_active_now": "当前活跃",
        "sess_dev_none": (
            "<h2>📱 没有设备</h2>"
            "<blockquote>💬 未找到该账号的活跃设备。</blockquote>"
        ),
        "sess_dev_kick_btn": "移除",
        "sess_dev_kicked": (
            "<h2>✅ 设备已移除</h2>"
            "<blockquote>💬 该设备已退出账号。</blockquote>"
        ),
        "sess_dev_kick_fail": (
            "<h2>❌ 未移除设备</h2>"
            "<blockquote>💬 无法移除该设备，请重试。</blockquote>"
        ),
        "sess_dev_unknown": "未知设备",
        "sess_dev_refresh": "刷新",
    },
    "id": {
        "sess_dev_btn": "Kelola Perangkat",
        "sess_dev_title": (
            "<h2>📱 Kelola Perangkat</h2>"
            "<blockquote>📱 <b>Nomor:</b> <code>{phone}</code><br>"
            "👤 <b>Nama:</b> {name}<br>"
            "🔗 <b>Username:</b> {username}</blockquote>"
            "<p>👇 <i>Ada {count} perangkat yang masuk ke akun ini.</i></p>"
        ),
        "sess_dev_current": "Perangkat ini",
        "sess_dev_active_now": "aktif sekarang",
        "sess_dev_none": (
            "<h2>📱 Tidak Ada Perangkat</h2>"
            "<blockquote>💬 Tidak ada perangkat aktif untuk akun ini.</blockquote>"
        ),
        "sess_dev_kick_btn": "Hapus",
        "sess_dev_kicked": (
            "<h2>✅ Perangkat Dihapus</h2>"
            "<blockquote>💬 Perangkat sudah keluar dari akun.</blockquote>"
        ),
        "sess_dev_kick_fail": (
            "<h2>❌ Perangkat Tidak Dihapus</h2>"
            "<blockquote>💬 Perangkat itu tidak bisa dihapus. Coba lagi.</blockquote>"
        ),
        "sess_dev_unknown": "Perangkat tidak dikenal",
        "sess_dev_refresh": "Segarkan",
    },
}

for _lang, _strings in SESSION_DEVICE_TEXT.items():
    SESSION_TEXT.setdefault(_lang, {}).update(_strings)

for _lang, _strings in SESSION_TEXT.items():
    TEXT.setdefault(_lang, {}).update(_strings)


def tr(user: dict | None, key: str) -> str:
    lang = (user or {}).get("language", "en")
    return TEXT.get(lang, TEXT["en"]).get(key, TEXT["en"].get(key, _EXTRA_DEFAULTS.get(key, key)))


_EXTRA_DEFAULTS = {
    "wp_maint": "WhatsApp service is currently under maintenance. Please try again later!",
    "wp_unavailable": "WhatsApp is not available right now.",
    "wp_opening": "Fetching live WhatsApp rates…",
    "wp_rates_busy": "WhatsApp live rates are temporarily busy. Please tap Try again.",
}


def t(key: str, user: dict | None = None) -> str:
    """Compatibility helper used by allapps.py and server4.py."""
    return tr(user, key)


def format_balance(user: dict | None, amount_inr: float | None = None) -> str:
    user = user or {}
    amount = float(user.get("balance", 0.0) if amount_inr is None else amount_inr)
    if user.get("currency", "INR") == "USD":
        return f"${amount / USD_RATE:,.2f}"
    return f"₹{amount:,.2f}"


def language_name(code: str) -> str:
    return LANGUAGES.get(code, LANGUAGES["en"])[1]

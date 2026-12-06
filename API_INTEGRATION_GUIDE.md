# MAISON Restaurant API integration guide

The API is a Django REST Framework service intended for the MAISON web frontend
and Flutter clients. Monetary values are decimal strings in Kyrgyz som (сом);
dates use `YYYY-MM-DD`, times use 24-hour `HH:MM`, and timestamps are ISO 8601.

## Base URL and interactive documentation

- Local: `http://localhost:8000`
- Render: `https://<your-render-service>.onrender.com`
- Swagger UI: `/api/docs/`
- ReDoc: `/api/redoc/`
- OpenAPI JSON: `/api/schema/`
- Health check: `GET /api/health/` -> `{"status":"ok"}`

Set `CORS_ALLOWED_ORIGINS` to the exact HTTPS origins of your web application,
comma-separated. Flutter native networking does not use browser CORS, but should
use HTTPS in production.

## Authentication and roles

Staff endpoints require a JWT access token:

```http
Authorization: Bearer <access>
Content-Type: application/json
```

`POST /api/auth/login/` takes a work email and password:

```json
{
  "email": "waiter@maison.kg",
  "password": "MaisonDemo2026!"
}
```

Successful login returns access/refresh tokens and the staff profile:

```json
{
  "access": "<jwt>",
  "refresh": "<jwt>",
  "profile": {
    "id": 2,
    "email": "waiter@maison.kg",
    "full_name": "Тимур Осмонов",
    "role": "waiter",
    "phone": "",
    "current_shift": {
      "id": 1,
      "name": "Вечерняя смена",
      "starts_at": "2026-12-06T16:00:00+06:00",
      "ends_at": null
    }
  }
}
```

Access tokens expire after 30 minutes and refresh tokens after 7 days.
`POST /api/auth/refresh/` accepts `{"refresh":"<jwt>"}` and returns a fresh
access token. `GET /api/auth/me/` returns the current profile.

Password recovery:

1. `POST /api/auth/forgot-password/` with `{"email":"waiter@maison.kg"}` sends
   reset instructions. Its response is deliberately identical for known and
   unknown email addresses. Configure SMTP environment variables in production.
2. The emailed frontend URL carries `uid` and `token`.
   `POST /api/auth/reset-password/` accepts
   `{"uid":"...","token":"...","new_password":"..."}`.

Roles: `admin` manages menu and analytics and can perform all staff operations;
`waiter` manages reservations, hall tables and assigned orders; `kitchen`
accesses the KDS queue and its preparation transitions. Public guests can read
the menu and create reservations without a token.

## Public menu and reservations

- `GET /api/menu/categories/` — active categories.
- `GET /api/menu/dishes/` — available dishes. Optional `category=<slug-or-id>`
  and `featured=true` filters. Responses use standard pagination:
  `{"count":1,"next":null,"previous":null,"results":[...]}`.
- `GET /api/menu/dishes/{id}/` — a dish, including `allergens_and_composition`.
- Admin-only menu writes: `POST`, `PUT`, `PATCH`, and `DELETE` on category and
  dish resources. Dish write fields include `category`, `title`, `slug`,
  `description`, `price`, `badge`, `allergens_and_composition`,
  `kitchen_station`, `is_featured`, `is_available`, and `image_url`.

Dish response example:

```json
{
  "id": 1,
  "category": 2,
  "category_title": "Основные блюда",
  "title": "Филе миньон",
  "slug": "file-minion",
  "description": "Нежная говяжья вырезка, приготовленная на гриле.",
  "price": "1890.00",
  "badge": "Хит",
  "allergens_and_composition": "Говядина, сливочное масло.",
  "kitchen_station": "hot",
  "is_featured": true,
  "is_available": true,
  "image_url": ""
}
```

`POST /api/reservations/` is public and accepts:

```json
{
  "guest_name": "Анастасия Иванова",
  "guest_phone": "+996555123456",
  "guest_email": "guest@example.com",
  "date": "2026-12-06",
  "time": "20:00",
  "duration_minutes": 120,
  "guests_count": 2,
  "guest_notes": "Столик у окна",
  "table": 4
}
```

Public submissions are always created with `status=awaiting_confirmation` and
`source=website`; clients cannot set an assigned staff member or override the
booking status. `table` is optional and, when provided, must not be occupied and
must have sufficient capacity. Response includes the generated `Б-024`-style
`code` and initial audit `history`.

Staff reservation routes:

- `GET /api/reservations/?date=2026-12-06&status=confirmed&search=Анастасия`
  returns `{"summary":{"total":18,"nearest_time":"20:00",
  "awaiting_confirmation":2},"results":[...]}`. `date`, `status`, and `search`
  are optional; search matches guest name, phone, and booking code.
- `GET /api/reservations/{id}/` returns reservation detail, audit `history`,
  and prior completed `previous_visits` for the guest phone number.
- `PATCH /api/reservations/{id}/` edits booking fields, status, table, or
  assigned staff. Example:

```json
{"status":"confirmed","table":4,"guest_notes":"Без орехов"}
```

- `DELETE /api/reservations/{id}/` cancels the reservation (soft delete) and
  records the change in its audit history.
- Staff can also `POST /api/reservations/` with `source` and status fields.

Reservation status values: `awaiting_confirmation`, `confirmed`, `checked_in`,
`completed`, `cancelled`. Source values: `phone`, `website`, `walk_in`, `social`.

## Hall and waiter workspace

- `GET /api/tables/` returns hall tables, capacity, occupancy, assigned waiter,
  active reservation and active order. Optional filter: `?status=free`.
- `POST /api/tables/{id}/assign-guest/` seats a reservation or walk-in:
  `{"reservation_id":24,"guests_count":2}` or
  `{"guest_name":"Walk-in","guests_count":3}`. Successful seating updates the
  table and reservation (if present).
- `POST /api/tables/{id}/release/` frees a table only when it has no active,
  unpaid/open orders. A conflict is returned otherwise.
- `GET /api/waiter/my-tables/` returns tables assigned to the current waiter,
  open orders, ready dishes, and counters.
- `POST /api/waiter/orders/{id}/mark-served/` marks ready items served. Waiters
  can only perform order actions on their own assigned orders.

Table statuses: `free`, `occupied`, `reserved`. The seeded hall contains `T01`
through `T12`, all in `Основной зал`.

## Orders, payments, and service

- `GET /api/orders/?status=preparing&order_type=dine_in&search=1042` returns
  `{"summary":{"active":1,"new":0,"preparing":1,"ready":0},"results":[...]}`.
  Filters are optional; `search` matches order number, guest, or table. Waiters
  see only their own orders.
- `POST /api/orders/` example:

```json
{
  "order_type": "dine_in",
  "table": 4,
  "guest_name": "Анастасия Иванова",
  "guest_count": 2,
  "items": [
    {"dish_id": 1, "quantity": 1, "notes": "Средняя прожарка"},
    {"dish_id": 3, "quantity": 1, "notes": "Без орехов"}
  ],
  "comment": "Подать вместе"
}
```

`order_type` values: `dine_in`, `takeaway`, `delivery`. Dine-in requires a
table; other order types cannot specify one. Item prices and kitchen stations
are snapshotted from available menu dishes. The response includes line totals,
order total, remaining balance, payment history, and audit history.

- `GET /api/orders/{id}/` — full order detail.
- `POST /api/orders/{id}/add-items/` — `{"items":[{"dish_id":1,"quantity":1,
  "notes":"Без орехов"}]}`; closed orders cannot be edited.
- `POST /api/orders/{id}/pay/` — `{"method":"cash","amount":"1890.00"}`.
  `amount` is optional (defaults to the remaining balance); partial payment is
  supported, overpayment is rejected. Methods: `cash`, `card`, `mobile`.
  Fully paid orders become `completed`; their table is freed when no other
  active order remains.
- `PATCH /api/orders/{id}/transfer-table/` — `{"table_id":6}`. Target table
  must be free.
- `POST /api/orders/{id}/comment/` — `{"comment":"Гость просит подать позже"}`.

Order statuses: `new`, `preparing`, `ready`, `served`, `completed`, `cancelled`.
The generated number uses the `№1042` format.

## Kitchen display system (KDS)

- `GET /api/kitchen/queue/?station=all` — groups order items under `new`,
  `preparing`, and `ready`, with order/table, station, cooking notes, and
  elapsed minutes. Station values: `all`, `hot`, `cold`.
- `POST /api/kitchen/orders/{id}/start/` moves new items to preparing.
- `POST /api/kitchen/orders/{id}/ready/` moves preparing items to ready.

Dish kitchen stations: `hot`, `cold`. Invalid transitions and orders without
items in the required state return a conflict response.

## Shift dashboard and analytics

- `GET /api/analytics/shift-overview/` (admin or waiter) returns the active
  shift, revenue/guest/order/booking/average-check KPIs, table occupancy,
  nearest reservations, active orders, and quick counts for new, preparing,
  and ready orders.
- `GET /api/analytics/report/?period=today` (admin only) returns revenue
  `time_series`, channel totals and revenue shares, popular dishes, and a
  comparison with the previous equivalent period.
- `period` values are `today`, `7d`, `month`, and `custom`. For custom periods
  provide `start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`; ranges are inclusive and
  limited to 367 days.

Analytics example:

```json
{
  "period": {"start_date":"2026-12-06","end_date":"2026-12-06"},
  "revenue":"180000.00",
  "time_series":[{"date":"2026-12-06","revenue":"180000.00"}],
  "channels":[
    {"order_type":"dine_in","label":"В зале","orders":60,
     "revenue":"150000.00","share_percent":"83.33"},
    {"order_type":"takeaway","label":"С собой","orders":10,
     "revenue":"20000.00","share_percent":"11.11"},
    {"order_type":"delivery","label":"Доставка","orders":5,
     "revenue":"10000.00","share_percent":"5.56"}
  ],
  "popular_dishes":[
    {"dish_id":1,"title":"Филе миньон","quantity":20,"revenue":"37800.00"}
  ],
  "comparison":{
    "previous_start_date":"2026-12-05","previous_end_date":"2026-12-05",
    "previous_revenue":"150000.00","revenue_change_percent":"20.00"
  }
}
```

Analytics revenue is based on completed orders. Shift overview revenue and
average check aggregate today's non-cancelled order totals, including open
checks, so the dashboard reflects current shift volume.

## Local development and Render deployment

Requires Python 3.12+. Install dependencies, configure environment variables
(copy `.env.example` and export its values in your shell), then run:

```powershell
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py seed_maison
python manage.py runserver
```

`DATABASE_URL` unset uses local SQLite. When set, the service parses the
PostgreSQL URL via `dj-database-url` and uses `psycopg`. Production requires a
strong `SECRET_KEY`; `DEBUG` defaults to `False`. `CORS_ALLOWED_ORIGINS`,
`ALLOWED_HOSTS`, SMTP credentials, and `FRONTEND_URL` are configured through
environment variables.

Render is configured in `render.yaml` with a persistent PostgreSQL database,
WhiteNoise static-file serving, and `/api/health/` health checks. Set
`CORS_ALLOWED_ORIGINS` and SMTP credentials in the Render environment. Build:

```sh
pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate
```

Start:

```sh
gunicorn maison_api.wsgi:application --bind 0.0.0.0:$PORT
```

Run `python manage.py seed_maison` manually for demo/staging environments. It
creates the `Б-024` reservation, `T01`–`T12`, orders `№1038`–`№1045` and
`№1101`–`№1152`, plus a shift dashboard fixture with 60 guests,
18 bookings, 180,000 сом gross order value, a 3,000 сом average check, and 7/12
tables occupied. It creates demo accounts with password `MaisonDemo2026!`:

- `admin@maison.kg` — admin
- `waiter@maison.kg` — waiter
- `kitchen@maison.kg` — kitchen

Do not seed demo credentials on a public production deployment. Change demo
passwords and configure a real email provider before exposing a deployment.

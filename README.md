# HostelHub (phase 1: login, dashboard, laundry queue)

## Run on Windows
1. Install Python 3 and VS Code. Keep MariaDB running. Open this folder in VS Code, then Terminal > New Terminal (Command Prompt).
2. `python -m venv venv`, then `venv\Scripts\activate`, then `pip install -r requirements.txt`
3. `copy .env.example .env` and put your MariaDB password in `.env`.
4. `mysql -u root -p`, then inside it `source database.sql` and `exit`. (This resets any existing `hostelhub` database.)
5. `flask --app app seed` (once; you choose the demo passwords), then `python app.py` and open http://127.0.0.1:5000

Demo student: aarav@demo.com. Admin: admin@demo.com. Passwords are the ones you typed during seeding.

## Cannot log in?
`flask --app app set-password admin admin@demo.com`
`flask --app app set-password student aarav@demo.com`
This keeps your data. Do not re-run `database.sql` for this: it deletes all accounts.

## Show the faculty
- View + JOIN + GROUP BY + subquery: `SELECT * FROM v_machine;` and `SELECT * FROM v_queue;`
- Stored procedures + transaction + row lock: join a queue; "Complete and start next" (`sp_join_queue`, `sp_next_wash`).
- Triggers: they alone change machine and queue status when a session starts or ends.
- UNIQUE constraint: a second active queue entry is rejected, even outside the website.
- Keys and CHECK: see `SHOW CREATE TABLE room;`

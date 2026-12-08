#!/bin/sh
# Container entry point: migrate, start the data-update scheduler, serve the site.
set -e

python manage.py migrate --noinput
# Kept pages from the previous release point at its old stylesheet; start empty.
python manage.py shell -c "from myapp.page_cache import clear_pages; clear_pages()" || true

if [ "${RUN_SCHEDULER:-1}" = "1" ]; then
    # Unless a full update has finished in the last 6 days, run one now: a brand-new
    # database, or an update that a restart or redeploy cut short, is picked up again.
    # The data jobs run at low priority (nice) so visitors' pages always come first on
    # the machine's one CPU: a regrade or backup once starved the site for minutes.
    nice -n 15 python manage.py update_all --if-older-than 6 &
    # One-off work a new release needs (backfilling new data), once; see catch_up.py.
    nice -n 15 python manage.py catch_up &
    nice -n 15 python manage.py run_scheduler &
fi

exec gunicorn analynix.wsgi:application \
    --bind 0.0.0.0:8080 \
    --workers "${WEB_CONCURRENCY:-2}" \
    --threads 8 \
    --timeout 60 \
    --access-logfile -

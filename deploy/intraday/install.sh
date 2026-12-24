set -e
T=$HOME/tom; I=$HOME/tom_intraday; S=/tmp/intraday_src
[ -e "$I" ] && { echo "ABORT: $I already exists"; exit 1; }
before=$(find $T/tom $T/*.py -name '*.py' | sort | xargs sha256sum | sha256sum)
mkdir -p $I/tom $I/tom_data $I/.streamlit $I/logs
cp $T/tom/*.py $I/tom/; cp $T/*.py $I/; cp $T/*.json $I/ 2>/dev/null || true; rm -f $I/price_cache.json $I/news_archive.json
cp $T/tom_data/nse_universe.json $I/tom_data/                     # public NSE price history only, none of TOM's records
python3 $S/make_costs.py $T/tom/costs.py $I/tom/costs.py
cp $S/intraday.py $S/own_news.py $I/tom/; cp $S/test_*.py $S/check.py $I/; install -m 755 $S/run.sh $I/run.sh
sed -i 's/st.cache_data(ttl=900)/st.cache_data(ttl=3600)/' $I/news_sentiment.py; grep -c 'ttl=3600' $I/news_sentiment.py
cp $S/cockpit.py $S/day_tax.py $S/test_day_tax.py $I/; grep -c 'tom_intraday' $I/cockpit.py
ln -s $T/.streamlit/fyers_token.json $I/.streamlit/fyers_token.json
cd $I && $T/.venv/bin/python -W ignore -m unittest test_intraday 2>&1 | tail -3
$I/run.sh check 2>&1 | grep -v -i -E 'streamlit|pkg_res|resource_filename'
( crontab -l; echo "25 9 * * 1-5 $I/run.sh day >> $I/logs/cron.log 2>&1" ) | crontab -
echo "== cron"; crontab -l
after=$(find $T/tom $T/*.py -name '*.py' | sort | xargs sha256sum | sha256sum); [ "$before" = "$after" ] && echo "TOM's code: unchanged" || echo "TOM's CODE CHANGED"
echo "TOM session: $(systemctl is-active tom-session.service)"; ls $I/tom_data
journalctl -u tom-minds.service --since -5d -o cat --no-pager | grep -i 'memory peak' | tail -3
rm -rf $S /tmp/install.sh

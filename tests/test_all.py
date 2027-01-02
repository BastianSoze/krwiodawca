import smtplib
from homeassistant.exceptions import HomeAssistantError
from aiohttp import ClientError
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest
from freezegun import freeze_time
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.krwiodawca import fuel as FU
from custom_components.krwiodawca import praise as PR
from custom_components.krwiodawca import loyalty as LO
from custom_components.krwiodawca import station as SN
from custom_components.krwiodawca import benefits as BE
from custom_components.krwiodawca import mail as MA
from custom_components.krwiodawca import export as EX
from custom_components.krwiodawca import geo, parsers, rules
from custom_components.krwiodawca.const import *
from custom_components.krwiodawca.rules import Donation as D

T = date(2027, 1, 1)
d = date

def fig(g, file, label): return f'<figure class="drop"><img src="/i/{file}" alt="{g}"><figcaption><strong>{g}</strong><span>{label}</span></figcaption></figure>'
def centre(city, figs, extra="", read="01.01.2027 21:00"):
    return f'<section class="centre" data-city="{city}"><div class="centre-heading"><h2>{city}</h2></div>{extra}<div class="drops">{figs}</div><h3>Płytki krwi</h3><div class="drops">{fig("0-","plytki-drop.php?x=1","Bardzo niski")}</div><p class="meta">Ostatni poprawny odczyt: {read}</p></section>'
def stock(lublin0="medium.svg"):
    return centre("Lublin", fig("0-", lublin0, "x") + fig("A+", "high.svg?v=2", "Wysoki"), '<div class="warning"><strong>Komunikat centrum:</strong> Prosimy</div>') + centre("Radom", fig("0-", "critical.svg", "x"), read="01.12.2026 10:00") + centre("Rzeszów", fig("0-","plasma.svg","tylko osocze") + fig("B-","critical.svg","x"))
def row(c, day, town, place, addr="", hours="9-13", status="", notes=""):
    cols = dict(date="", centre=c, town=town, place=place, address=addr, hours=hours, type="Mobilna", staff="", notes=notes, status=status, signup="", map='<a href="https://m/x">Mapa</a>', source="")
    return f'<tr data-centre="{c}" data-date="{day}">' + "".join(f'<td data-col="{k}">{v}</td>' for k, v in cols.items()) + "</tr>"
DRIVES = "<table><tbody>" + row("Radom","2027-01-09","","ul. Warszawska","Kozienice, ul. Warszawska – ambulans") + row("Rzeszów","2027-01-05","Jarosław","Rynek") + row("Radom","2027-01-10","Zwoleń","X",status="Zamknięta") + "</tbody></table>"
YEAR = """<table><tr><td colspan=7>ROCZNY HARMONOGRAM TERENOWYCH AKCJI 2027</td></tr><tr><td>L.p.</td><td colspan=2>Miejsce</td><td>s/a</td><td>Daty</td><td>Ilość</td><td>Godziny</td></tr>
<tr><td>1</td><td rowspan=2>Abramów</td><td rowspan=2>Szkoła</td><td>stacjonarnie</td><td>17.01, 17.10</td><td>2</td><td rowspan=2>9.00-13.00</td></tr><tr><td>2</td><td>ambulans</td><td>13.06</td><td>1</td></tr>
<tr><td>3</td><td rowspan=2>Świdnik</td><td>Kino</td><td>ambulans</td><td>31.01</td><td>1</td><td>9.00-14.00</td></tr><tr><td>4</td><td>PZL</td><td>ambulans</td><td>7.06, 06.09</td><td>2</td><td>8-12</td></tr>
<tr><td>5</td><td>Piotrków Drugi</td><td>Centrum Kultury</td><td>ambulans</td><td>21.03</td><td>1</td><td>9.00-13.00</td></tr></table>"""
NOW = "<table><tr><th></th><th>Data akcji</th><th>Godziny rejestracji</th><th>Lokalizacja</th><th>Miejscowość</th><th>Ulica</th><th>Mapa dojazdu</th></tr><tr><td><img src='/img/autobus.png'></td><td>2027-01-31</td><td>9-15</td><td>Kino</td><td>Świdnik</td><td>x</td><td></td></tr></table>"

def test_intervals():
    w, p, t = D(d(2026,12,1), WHOLE, 450), D(d(2026,12,1), PLASMA, 600), D(d(2026,12,1), PLATELETS, 250)
    exp = {WHOLE:(56,2,2), PLASMA:(28,14,2), PLATELETS:(28,2,14)}
    for now, days in exp.items():
        for prev, n in zip((w, p, t), days):
            assert rules.next_date(now, MALE, [prev], T) == d(2026,12,1) + timedelta(n)
    # osocze po krwi nie skraca 8 tygodni
    assert rules.next_date(WHOLE, MALE, [w, D(d(2026,12,28), PLASMA, 600)], T) == d(2027,1,26)
    assert rules.next_date(WHOLE, MALE, [], T) is None
    assert rules.next_date(WHOLE, MALE, [D(d(2027,2,1), WHOLE, 450, planned=True)], T) is None

def test_combo():
    c = D(d(2026,12,1), COMBO, 250, 1, plasma_ml=200)
    assert [(rules.next_date(k, MALE, [c], T) - c.day).days for k in KINDS] == [2,14,14,14]
    assert [rules.INTERVAL[COMBO][k] for k in KINDS] == [28,14,14,14]
    f = lambda ml, x: rules.badge_ml(D(T, COMBO, 250, x, plasma_ml=ml))
    assert [f(200,1), f(301,1.1), f(100,1), f(200,.4), f(100,.4), f(400,1)] == [650,1200,500,200,0,650]
    assert D.from_dict(c.as_dict()) == c and rules.tax([c], 2026, T)["by_kind_ml"] == {WHOLE:0, PLASMA:200, PLATELETS:250}
    assert rules.count_year(PLASMA, [c], T) == 1 and rules.count_year(PLATELETS, [c], T) == 0

def test_year_limit():
    days = [d(2026,2,1)+timedelta(70*i) for i in range(4)]
    don = [D(x, WHOLE, 450) for x in days]
    assert rules.next_date(WHOLE, FEMALE, don, T) == d(2027,2,1)
    assert rules.next_date(WHOLE, MALE, don, T) == days[-1]+timedelta(56)
    assert rules.year_limit(PLATELETS, MALE) is None

def test_badge_tax_drops():
    assert [rules.badge_ml(D(T,PLASMA,x)) for x in (100,150,600,650)] == [0,200,200,250]
    assert [rules.badge_ml(D(T,PLATELETS,250,x)) for x in (.4,.5,1,1.5)] == [0,500,500,1000]
    assert rules.badge(MALE, 5.99)["missing"] == 0.01 and rules.badge(MALE, 6)["title"] == "ZHDK III stopnia"
    assert rules.badge(FEMALE, 15)["next"] == "Zasłużony dla Zdrowia Narodu" and rules.badge(FEMALE, 20)["next"] is None
    don = [D(d(2026,5,1),WHOLE,450), D(d(2026,12,31),PLASMA,600), D(T,WHOLE,450)]
    assert rules.tax(don, 2026, T)["amount"] == 136.5 and rules.tax(don, 2027, T)["amount"] == 117
    assert [rules.drops(D(T,k,1), s, LO.RULES) for k in TYPES for s in (FEMALE, MALE)] == [6,4,1,1,4,4] and rules.drops(D(T,COMBO,1), MALE, LO.RULES) == 4
    assert rules.leave(D(d(2026,12,31),WHOLE,450)) == (d(2026,12,31), T)

@pytest.mark.parametrize("f,l,r", [("a/critical.svg?v=1","",CRITICAL),("drop.php?a","Stan: średni",MEDIUM),("drop.php","Stan: wysoki",HIGH),("drop.php","Wypełnienie kropli: 50%",MEDIUM),("drop.php","10%",CRITICAL),("drop.php","80%",SUFFICIENT),("plytki-drop.php","Bardzo niski",CRITICAL),("x","",UNKNOWN)])
def test_level(f, l, r): assert parsers.level(f, l) == r

def test_parsers():
    s = parsers.parse_stock(stock())
    assert s["Lublin"].levels == {"0-": MEDIUM, "A+": HIGH} and s["Lublin"].platelets == {"0-": CRITICAL} and s["Lublin"].message == "Prosimy"
    assert s["Lublin"].read == datetime(2027,1,1,21)
    dr = parsers.parse_drives(DRIVES)
    assert [x.town for x in dr] == ["Kozienice","Jarosław","Zwoleń"] and [x.closed for x in dr] == [False,False,True]
    y = parsers.parse_lublin_year(YEAR)
    assert [(x.day, x.town, x.place, x.hours, x.kind) for x in y][:4] == [(d(2027,1,17),"Abramów","Szkoła","9.00-13.00","Stacjonarna"),(d(2027,10,17),"Abramów","Szkoła","9.00-13.00","Stacjonarna"),(d(2027,6,13),"Abramów","Szkoła","9.00-13.00","Mobilna"),(d(2027,1,31),"Świdnik","Kino","9.00-14.00","Mobilna")]
    assert len(y) == 7
    n = parsers.parse_lublin_now(NOW); assert len(n) == 1 and n[0].kind == "Mobilna"
    assert len(parsers.merge_lublin(n, y)) == 7
    assert parsers.parse_stock("<p>x") == {} and [x.town for x in parsers.parse_drives(DRIVES, {"Rzeszów"})] == ["Jarosław"]
    for f in (parsers.parse_lublin_year, parsers.parse_drives):
        with pytest.raises(ValueError): f("<p>")

def test_geo():
    assert geo.voivodeship_at(51.10, 22.5) == "lubelskie"
    assert [c for c,_ in geo.nearest_centres(51.10, 22.5)] == ["Lublin","Radom","Rzeszów"]
    assert geo.find("Kurów","Łódź") is None and geo.find("Kurów","Lublin")[2] == "lubelskie"
    assert geo.find("Horyniec-Zdrój","Lublin")[2] == "podkarpackie"
    assert geo.town_from_text("Radom","","Zespół Szkół Budowlanych Radom, ul. Kościuszki 7") == "Radom"

def hit(n,g,p,lat,lon,w="lubelskie"): return {"name":n,"lat":str(lat),"lon":str(lon),"address":{k:v for k,v in {"village":n,"municipality":g,"county":p,"state":"województwo "+w}.items() if v}}
def table(head, rows): return "<table>" + (f"<tr><td colspan=2>{head}</td></tr>" if head else "") + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in rows) + "</table>"
def mol(e, l, p, w): return [("ON Evo",f"{e} gr. / litr"),("LPG",f"{l} gr. / litr"),("ON Evo Plus",f"{p} gr. / litr"),("Myjnia",f"{w}%")]
HEADS = ["Honorowy Dawca Krwi przez 3 miesiące", "Zasłużony Honorowy Dawca Krwi III stopnia / II stopnia", "Zasłużony Honorowy Dawca Krwi I stopnia", "Honorowy Dawca Krwi – Zasłużony dla Zdrowia Narodu"]
def fuel_page(inside=True, e=8):
    o = table("HDK, ZHDK, Zasłużony dla Zdrowia Narodu", [("EFECTA 95","0,08 zł/ litr"),("VERVA ON","0,12 zł/ litr"),("Myjnia automatyczna","10,0%")])
    m = [mol(e,5,12,15), mol(10,8,16,15), mol(12,10,20,15), mol(15,12,25,20)]
    return '<html><head><meta property="article:modified_time" content="2026-11-05T10:00:00+01:00"></head><body><h2>ORLEN</h2>' + o + "<h2>MOL i LOTOS</h2>" + "".join(table(h, r) if inside else f"<p><strong>{h}</strong></p>" + table("", r) for h, r in zip(HEADS, m)) + "</body></html>"

def card(city, kind, name, addr, url, hours, phone="81 442 10 40"):
    return f'''<article class="kw-card"><header class="kw-card-head"><div class="kw-meta"><span class="kw-city">{city}</span> <span class="kw-kind">{kind}</span></div><h3>{name}</h3><p class="kw-parent"></p></header><div class="kw-contacts"><div class="kw-contact"><span class="kw-contact-label">Adres punktu</span><div class="kw-contact-value">{addr}</div></div><div class="kw-contact"><span class="kw-contact-label">Telefon - centrala</span><div class="kw-contact-value">81 532 62 76 i 77</div></div><div class="kw-contact"><span class="kw-contact-label">Telefon - rejestracja dawców</span><div class="kw-contact-value">{phone}</div></div></div><details class="kw-details"><summary>Godziny przyjmowania dawców</summary><div class="kw-details-body"><section class="kw-info-block"><h4>Godziny rejestracji dawców</h4><div class="kw-info-content"> {hours} </div></section></div></details><a class="kw-action" href="{url}">Strona punktu</a><a class="kw-action" href="https://www.google.com/maps/search/?api=1">Lokalizacja na mapie</a></article>'''
WEEK = "poniedziałek: 7:00 - 13:30 wtorek: 7:00 - 17:00 środa: 7:00 - 13:30 czwartek: 7:00 - 17:00 piątek: 7:00 - 13:30 sobota: 7:30 - 13:30"
def points(phone="81 442 10 40", week=WEEK):
    return '<section class="kw-province"><h2>Województwo lubelskie</h2><div class="kw-grid">' + card("Lublin","Centrum krwiodawstwa","RCKiK w Lublinie","ul. Żołnierzy Niepodległej 8, 20-078 Lublin","http://www.rckik.lublin.pl/",week,phone) + card("Puławy","Oddział terenowy","RCKiK Lublin - Oddział Terenowy: Puławy","ul. Bema 1, 24-100 Puławy","http://www.rckik.lublin.pl/","poniedziałek - piątek: 7:30 - 11:00") + '</div></section><section class="kw-province"><h2>Województwo mazowieckie</h2>' + card("Warszawa","Centrum krwiodawstwa","RCKiK w Warszawie","ul. Saska 63/75, 03-948 Warszawa","https://www.rckik-warszawa.com.pl/","pn-pt") + "</section>"
LUBLIN_HOME = '<html><body><nav><a href="/aktualne-zmiany-organizacji-pracy-ot.html">Aktualne zmiany organizacji pracy Oddziałów</a></nav><article><h2>Jak często można oddawać krew?</h2><a href="/plik.pdf">zmiany godzin</a><a href="https://example.com/x">komunikat</a><p>RhD (-) poziom niski</p><a href="https://www.facebook.com/sharer/sharer.php?u=x">Udostępnij</a><iframe src="https://www.facebook.com/v2.6/plugins/like_box.php?href=https%3A%2F%2Fwww.facebook.com%2FRCKiKLublin%2F&amp;width=300"></iframe><a href="https://twitter.com/rckik_test?lang=pl">X</a></article></body></html>'
LUBLIN_CHANGES = '''<html><body><article><header><h1>Aktualne zmiany organizacji pracy Oddziałów Terenowych oraz Siedziby</h1></header><div>Szanowni Państwo, informujemy o zmianach w funkcjonowaniu Siedziby Głównej RCKiK Lublin oraz Terenowych Oddziałów.</div><div>AKTUALIZACJA: 03.12.2026 r.</div><div dir="auto">&nbsp;<div><div dir="auto">Siedziba Główna:</div><div dir="auto">- 31.12.2026 r. (czwartek) Godziny rejestracji dawców od 7.00 do 13.30</div><div dir="auto"><span>- 02.01.2027 r. (sobota) Siedziba będzie nieczynna</span></div>%s</div><div><div dir="auto">TO Puławy:</div><div>- 17.01.2027 r. Oddział będzie nieczynny. W tym dniu zapraszamy na akcję w Grupie Azoty, al. Tysiąclecia P.P. 13. Rejestracja dawców w godz. 8.30-13.00</div></div><div>POZOSTAŁE ODDZIAŁY PRACUJĄ BEZ ZMIAN</div></div></article></body></html>'''
def base(m, **k):
    m.get(FU.URL_FUEL, text=fuel_page()); m.get(SN.URL_POINTS, text=k.get("points") or points())
    for u in LO.PAGES: m.get(u, text=k.get("program") or "<p>Program lojalnościowy 2022-2026</p>")
    m.get("https://www.rckik.lublin.pl/", text=LUBLIN_HOME); m.get("https://www.rckik.lublin.pl/aktualne-zmiany-organizacji-pracy-ot.html", text=LUBLIN_CHANGES % k.get("extra",""))

@pytest.fixture(autouse=True)
def _fuel(aioclient_mock):
    base(aioclient_mock)
    with patch("custom_components.krwiodawca.web.resolve", return_value=["93.184.216.34"]): yield

@pytest.mark.parametrize("inside", [True, False])
def test_fuel_parser(inside):
    r = FU.parse_fuel(fuel_page(inside))
    assert r["updated"] == "2026-11-05" and r["orlen"] == {"EFECTA 95":"8 gr/l","VERVA ON":"12 gr/l","Myjnia automatyczna":"10%"}
    assert [FU.best(r["mol"][s]) for s in FU.STATUSES] == ["12 gr/l","16 gr/l","20 gr/l","25 gr/l"]
    assert FU.parse_fuel("<table></table>") is None

async def test_praise(hass, freezer):
    assert all(len(t) < 200 for x in PR.DONATION.values() for t in x) and set(PR.BADGE) >= {rules.badge(MALE, n)["title"] for n in (1,6,12,18,20)}
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"earlier_litres":5.2,"notify":["tel"]}); e.add_to_hass(hass)
    sent=[]; hass.services.async_register("notify","tel",callback(lambda c: sent.append((c.data["title"], c.data["message"]))))
    assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True); sent.clear()
    S="sensor.krwiodawca_jan_praise"; dd = e.runtime_data; W = PR.DONATION[WHOLE]
    assert hass.states.get(S).state == PR.EMPTY
    await dd.async_put(D(d(2026,10,1),WHOLE,450)); await hass.async_block_till_done()
    assert sent == [] and hass.states.get(S).state == W[0]
    x = D(d(2027,1,1),WHOLE,450); await dd.async_put(x); await hass.async_block_till_done()
    assert sent[0] == ("Brawo, Jan!", W[1]) and sent[1][0] == "Jan: ZHDK III stopnia" and PR.BADGE["ZHDK III stopnia"] in sent[1][1] and sent[2][0] == "Jan: odblokowane zniżki" and "Leki" in sent[2][1]
    a = hass.states.get(S).attributes; assert a["odznaka"] == "ZHDK III stopnia" and len(a["wszystkie"]) == 2
    x.ml = 460; await dd.async_put(x); await hass.async_block_till_done(); assert len(sent) == 3
    with pytest.raises(Exception, match="29.01.2027"): await dd.async_put(D(d(2027,1,20),COMBO,250,plasma_ml=200))
    assert hass.states.get("sensor.krwiodawca_jan_planned").state == "unknown"
    await dd.async_put(D(d(2027,2,1),PLASMA,600)); await hass.async_block_till_done(); assert len(sent) == 3
    freezer.move_to("2027-02-01 12:00:00+00:00"); assert await dd.async_confirm(); await hass.async_block_till_done(); assert sent[3][1] == PR.DONATION[PLASMA][0]
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_fuel(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"notify":["tel"]}); e.add_to_hass(hass)
    sent=[]; hass.services.async_register("notify","tel",callback(lambda c: sent.append(c.data["message"])))
    assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True); sent.clear()
    S = "sensor.krwiodawca_jan_fuel"; dd = e.runtime_data
    assert hass.states.get(S).state == "unknown" and hass.states.get(S).attributes["odblokowane"] is False and "orlen" not in hass.states.get(S).attributes
    await dd.async_put(D(d(2026,11,30), WHOLE, 450)); await hass.async_block_till_done()
    assert hass.states.get(S).state == "ORLEN do 12 gr/l, MOL do 12 gr/l" and len(sent) == 1 and "ORLEN do 12" in sent[0] and "Sklepy" in sent[0], sent
    sent.clear()
    assert hass.states.get(S).attributes["mol_ważna_do"] == d(2027,2,28)
    aioclient_mock.clear_requests(); aioclient_mock.get(FU.URL_FUEL, text=fuel_page(e=13)); await dd.async_check_fuel(); await hass.async_block_till_done()
    assert len(sent) == 1 and "MOL do 13 gr/l" in sent[0]
    aioclient_mock.clear_requests(); aioclient_mock.get(FU.URL_FUEL, text="<p>"); await dd.async_check_fuel()
    assert hass.states.get(S).attributes["odczyt_udany"] is False and hass.states.get(S).attributes["mol_do"] == "13 gr/l" and len(sent) == 1
    assert await hass.config_entries.async_unload(e.entry_id)

def mock(aio, s=None):
    aio.clear_requests(); base(aio)
    aio.get(URL_STOCK, text=s or stock()); aio.get(URL_DRIVES, text=DRIVES); aio.get(URL_LUBLIN_YEAR, text=YEAR); aio.get(URL_LUBLIN_NOW, text=NOW)
    aio.get(URL_GEOCODE, json=[{"lat":"51.06","lon":"22.62"}, hit("Przykładów","gmina Przykładowa","powiat lubelski",51.10,22.5), hit("Przykładów","gmina Przykładowa","powiat lubelski",51.101,22.5), hit("Przykładów Dolny","gmina X","powiat y",51,22)])

async def test_region(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    mock(aioclient_mock)
    sent = []
    hass.services.async_register("notify", "mobile_app_tel", callback(lambda c: sent.append(c.data)))
    f = await hass.config_entries.flow.async_init(DOMAIN, context={"source":"user"})
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {"next_step_id":"region"})
    assert [str(k) for k in f["data_schema"].schema] == ["town","distance"]
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        f = await hass.config_entries.flow.async_configure(f["flow_id"], {"town":"Przykładów","distance":40})
        assert f["step_id"] == "station"; opts = [o["label"] for o in f["data_schema"].schema["station"].config["options"]]; assert opts == ["ul. Żołnierzy Niepodległej 8, 20-078 Lublin (centrum krwiodawstwa, 17 km)", "Bez stacji"], opts
        f = await hass.config_entries.flow.async_configure(f["flow_id"], {"station": f["data_schema"]({})["station"]})
        await hass.async_block_till_done(wait_background_tasks=True)
    e = f["result"]; assert e.state is config_entries.ConfigEntryState.LOADED
    st = hass.states
    ids = {s.entity_id for s in st.async_all()}; print(sorted(ids))
    assert st.get("sensor.krwiodawca_voivodeship").state == "lubelskie"
    assert st.get("sensor.krwiodawca_voivodeship").attributes["powiat"] == "lubelski" and st.get("sensor.krwiodawca_voivodeship").attributes["gmina"] == "Przykładowa"
    assert st.get("sensor.krwiodawca_stock_lublin").state == MEDIUM
    assert st.get("sensor.krwiodawca_stock_rzeszow") is None and st.get("sensor.krwiodawca_stock_radom") is None
    assert st.get("sensor.krwiodawca_shortages").state == "0"  # Rzeszów to inne województwo
    dr = st.get("sensor.krwiodawca_drives").attributes["akcje"]
    assert [x["miejscowość"] for x in dr] == ["Świdnik","Piotrków Drugi","Świdnik","Świdnik"], dr
    assert dr[1]["odległość_km"] < 15
    O = hass.config_entries.options
    f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"notifications"})
    f = await O.async_configure(f["flow_id"], {"events":["shortage"],"notify":["mobile_app_tel"],"in_ha":True,"time":"07:30:00","days":2,"threshold":"critical","groups":["0-"]})
    await hass.async_block_till_done(wait_background_tasks=True)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"area"})
        f = await O.async_configure(f["flow_id"], {"town":"Przykładów","distance":40,"extra":{"extra_voivodeships":["mazowieckie"],"extra_towns":["Jarosław"]}})
        assert f["step_id"] == "station"; f = await O.async_configure(f["flow_id"], f["data_schema"]({}))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert e.options["events"] == ["shortage"] and e.options["place"]["powiat"] == "lubelski"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [x["miejscowość"] for x in st.get("sensor.krwiodawca_drives").attributes["akcje"]][:3] == ["Jarosław","Kozienice","Świdnik"]
    assert "sensor.krwiodawca_stock_warszawa" in {s.entity_id for s in st.async_all()}
    mock(aioclient_mock, stock("critical.svg"))
    e.runtime_data._stock_at = None; await e.runtime_data.async_refresh(); await hass.async_block_till_done()
    assert st.get("binary_sensor.krwiodawca_shortage").state == "on" and len(sent) == 1 and "Lublin 0-" in sent[0]["message"]
    e.runtime_data._stock_at = None; await e.runtime_data.async_refresh(); await hass.async_block_till_done(); assert len(sent) == 1
    # przełączniki działają bez ponownego wczytania
    rd = e.runtime_data
    for k in ("new_drive","shortage_end","drive_soon"):
        await hass.services.async_call("switch","turn_on",{"entity_id":f"switch.krwiodawca_{k}"},blocking=True)
    await hass.async_block_till_done(); assert e.runtime_data is rd and st.get("switch.krwiodawca_new_drive").state == "on"
    global DRIVES; old = DRIVES; DRIVES = DRIVES.replace("</tbody>", row("Rzeszów","2027-01-06","Jarosław","Nowa") + "</tbody>")
    mock(aioclient_mock); DRIVES = old; rd._fetched.clear(); rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True)
    assert [x["title"] for x in sent[1:]] == ["Zapasy krwi się poprawiły","Nowa akcja poboru krwi w pobliżu"], sent
    freezer.move_to("2027-01-03 06:30:00+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done(wait_background_tasks=True)
    assert sent[-1]["title"] == "Zbliża się akcja poboru krwi" and "05.01 Jarosław" in sent[-1]["message"]
    await hass.services.async_call("switch","turn_off",{"entity_id":"switch.krwiodawca_shortage"},blocking=True)
    n = len(sent); mock(aioclient_mock, stock("critical.svg")); rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(); assert len(sent) == n
    ev = await hass.services.async_call("calendar","get_events",{"entity_id":"calendar.krwiodawca_drives_calendar","start_date_time":"2027-01-01 00:00:00","end_date_time":"2027-02-01 00:00:00"},blocking=True,return_response=True)
    assert len(ev["calendar.krwiodawca_drives_calendar"]["events"]) == 4
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        hass.config_entries.async_update_entry(e, options={**e.options, "extra_voivodeships": []}); await hass.async_block_till_done(wait_background_tasks=True)
    assert st.get("sensor.krwiodawca_stock_warszawa") is None and st.get("sensor.krwiodawca_stock_lublin")
    mock(aioclient_mock, "<p>awaria</p>"); e.runtime_data._stock_at = None; await e.runtime_data.async_refresh()
    assert st.get("sensor.krwiodawca_stock_lublin").state == "unavailable"
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_donor(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    f = await hass.config_entries.flow.async_init(DOMAIN, context={"source":"user"})
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {"next_step_id":"donor"})
    f = await hass.config_entries.flow.async_configure(f["flow_id"], {"name":"Jan","sex":MALE,"blood_group":"0+","earlier_litres":5.5})
    await hass.async_block_till_done(); e = f["result"]; st = hass.states; S = "sensor.krwiodawca_jan_"
    assert st.get(S+"next_whole").state == "unknown" and st.get(S+"next_whole").attributes["można_już"]
    async def call(dom, srv, **k): await hass.services.async_call(dom, srv, k, blocking=True); await hass.async_block_till_done()
    await call("date","set_value",entity_id="date.krwiodawca_jan_form_date",date="2026-12-10")
    await call("button","press",entity_id="button.krwiodawca_jan_save")
    with pytest.raises(Exception): await call("button","press",entity_id="button.krwiodawca_jan_save")
    assert st.get(S+"next_whole").state == "2027-02-04" and st.get(S+"next_plasma").state == "2027-01-07"
    assert st.get(S+"total").state == "5.95" and st.get(S+"tax_last_year").state == "58.5" and st.get(S+"badge").attributes["brakuje_l"] == 0.05
    assert st.get(S+"drops").state == "0" and st.get(S+"drops").attributes["program_trwa"] is False
    await call(DOMAIN,"add_donation",config_entry_id=e.entry_id,date="2027-01-20",type=PLASMA)
    assert st.get(S+"planned").state == "2027-01-20" and st.get(S+"total").state == "5.95" and st.get(S+"leave").state == "20.01 – 21.01.2027"
    with pytest.raises(Exception): await call("button","press",entity_id="button.krwiodawca_jan_confirm")
    freezer.move_to("2027-01-20 12:00:00+00:00")
    await call("button","press",entity_id="button.krwiodawca_jan_confirm")
    assert st.get(S+"planned").state == "unknown" and st.get(S+"tax_this_year").state == "156.0" and st.get(S+"drops").state == "0"
    assert st.get(S+"badge").state == "ZHDK III stopnia"
    for k, v in (("amount_plasma", 655), ("amount_platelets", 300), ("platelet_doses", 2)): await call("number","set_value",entity_id="number.krwiodawca_jan_"+k,value=v)
    await call("select","select_option",entity_id="select.krwiodawca_jan_form_type",option=PLATELETS)
    await call("date","set_value",entity_id="date.krwiodawca_jan_form_date",date="2027-01-19"); await call("button","press",entity_id="button.krwiodawca_jan_save")
    p = next(x for x in e.runtime_data.donations if x.kind == PLATELETS); assert (p.ml, p.doses) == (300, 2)
    await hass.config_entries.async_reload(e.entry_id); await hass.async_block_till_done(); assert float(st.get("number.krwiodawca_jan_amount_plasma").state) == 655
    await e.runtime_data.async_remove(p.id)
    await call("select","select_option",entity_id="select.krwiodawca_jan_form_type",option=COMBO); await call("number","set_value",entity_id="number.krwiodawca_jan_amount_extra_plasma",value=180)
    await call("date","set_value",entity_id="date.krwiodawca_jan_form_date",date="2027-01-18"); await call("button","press",entity_id="button.krwiodawca_jan_save")
    p = next(x for x in e.runtime_data.donations if x.kind == COMBO); assert (p.ml, p.plasma_ml, p.total) == (300, 180, 480)
    O = hass.config_entries.options; f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"history"}); f = await O.async_configure(f["flow_id"], {"donation":p.id})
    f = await O.async_configure(f["flow_id"], {"day":"2027-01-18","kind":COMBO,"ml":260,"plasma_ml":190,"doses":1}); await hass.async_block_till_done()
    p = next(x for x in e.runtime_data.donations if x.kind == COMBO); assert (p.ml, p.plasma_ml) == (260, 190)
    await e.runtime_data.async_remove(p.id)
    f = await hass.config_entries.options.async_init(e.entry_id)
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"next_step_id":"history"})
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"donation": e.runtime_data.donations[0].id})
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"day":"2026-12-10","kind":WHOLE,"ml":450,"delete":True}); assert f["step_id"] == "delete" and "10.12.2026" in f["description_placeholders"]["donation"]
    f2 = await hass.config_entries.options.async_configure(f["flow_id"], {"sure":False}); assert f2["reason"] == "kept" and len(e.runtime_data.donations) == 2
    f = await hass.config_entries.options.async_init(e.entry_id); f = await hass.config_entries.options.async_configure(f["flow_id"], {"next_step_id":"history"}); f = await hass.config_entries.options.async_configure(f["flow_id"], {"donation": e.runtime_data.donations[0].id})
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"day":"2026-12-10","kind":WHOLE,"ml":450,"delete":True}); f = await hass.config_entries.options.async_configure(f["flow_id"], {"sure":True})
    await hass.async_block_till_done(); assert len(e.runtime_data.donations) == 1
    f = await hass.config_entries.options.async_init(e.entry_id)
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"next_step_id":"settings"})
    f = await hass.config_entries.options.async_configure(f["flow_id"], {"sex":MALE,"leave":False,"tax":False,"loyalty":False})
    await hass.async_block_till_done(); assert st.get(S+"leave") is None and st.get(S+"tax_this_year") is None
    await hass.config_entries.async_reload(e.entry_id); await hass.async_block_till_done()
    assert len(e.runtime_data.donations) == 1 and e.runtime_data.donations[0].ml == 600
    ev = e.runtime_data
    await call(DOMAIN,"remove_donation",config_entry_id=e.entry_id,donation_id=ev.donations[0].id)
    assert not ev.donations
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_reminder(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-02-04 07:59:50+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"notify":["tel"]}); e.add_to_hass(hass)
    sent=[]; hass.services.async_register("notify","tel",callback(lambda c: sent.append(c.data["title"])))
    assert await hass.config_entries.async_setup(e.entry_id); await e.runtime_data.async_put(D(d(2026,12,10),WHOLE,450))
    mine = lambda: [x for x in sent if "oddać" in x]; dd = e.runtime_data
    async def days(month, *numbers):
        for n in numbers:
            freezer.move_to(f"2027-{month:02}-{n:02} 08:00:01+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done()
    await dd.async_put(D(d(2026,12,20),WHOLE,450)); await days(2, 10)  # termin 14.02
    assert mine() == []
    await days(2, 11, 12, 13, 14, 15, 20); assert mine() == ["Jan: za 3 dni możesz oddać krew"]
    await days(2, 21, 22, 27); assert mine()[1:] == ["Jan: nadal możesz oddać krew"]
    sent.clear(); await dd.async_put(D(d(2027,2,27),WHOLE,450)); await days(4, 20, 21, 24); assert mine() == ["Jan: za 3 dni możesz oddać krew"]
    await dd.async_put(D(d(2027,4,25),WHOLE,450)); await days(5, 1, 3, 10); assert len(mine()) == 1  # zdążył oddać
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_town_search(hass, aioclient_mock):
    async def start(name):
        f = await hass.config_entries.flow.async_init(DOMAIN, context={"source":"user"})
        f = await hass.config_entries.flow.async_configure(f["flow_id"], {"next_step_id":"region"})
        return await hass.config_entries.flow.async_configure(f["flow_id"], {"town":name,"distance":30})
    aioclient_mock.get(URL_GEOCODE, json=[]); f = await start("Xyz"); assert f["errors"] == {"town":"not_found"}
    aioclient_mock.clear_requests(); base(aioclient_mock); aioclient_mock.get(URL_GEOCODE, status=500); assert (await start("Xyz"))["errors"] == {"town":"search_failed"}
    mock(aioclient_mock); aioclient_mock.clear_requests(); base(aioclient_mock)
    aioclient_mock.get(URL_STOCK, text=stock()); aioclient_mock.get(URL_DRIVES, text=DRIVES); aioclient_mock.get(URL_LUBLIN_YEAR, text=YEAR); aioclient_mock.get(URL_LUBLIN_NOW, text=NOW)
    aioclient_mock.get(URL_GEOCODE, json=[hit("Dąbrowa","gmina Przykładowa","powiat lubelski",51.09,22.59), hit("Dąbrowa","gmina Przykładowa","powiat legionowski",52.38,20.92,"mazowieckie"), hit("Radom","","",51.4,21.15,"mazowieckie")])
    f = await start(" dąbrowa "); assert f["step_id"] == "pick"
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        f = await hass.config_entries.flow.async_configure(f["flow_id"], {"place":"1"}); f = await hass.config_entries.flow.async_configure(f["flow_id"], {"station":"none"}); await hass.async_block_till_done(wait_background_tasks=True)
    s = hass.states.get("sensor.krwiodawca_voivodeship"); assert s.state == "mazowieckie" and s.attributes["powiat"] == "legionowski" and "Warszawa" in s.attributes["najbliższe_centra_km"]
    from custom_components.krwiodawca.search import parse_places
    assert parse_places([hit("Radom","","",51.4,21.15,"mazowieckie")], "Radom")[0]["powiat"] == "Radom (miasto na prawach powiatu)"
    assert await hass.config_entries.async_unload(f["result"].entry_id)

async def test_sources_and_new_drives(hass, aioclient_mock, freezer, hass_storage):
    """Awaria źródła, geokodowanie i zmiana promienia nie mogą udawać nowych akcji."""
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":20,"events":["new_drive"],"notify":["tel"]}); e.add_to_hass(hass)
    sent=[]; hass.services.async_register("notify","tel",callback(lambda c: sent.append(c.data["message"])))
    def web(year=YEAR, now=NOW, bad=()):
        aioclient_mock.clear_requests(); base(aioclient_mock); aioclient_mock.get(URL_STOCK, text=stock()); aioclient_mock.get(URL_GEOCODE, json=[{"lat":"51.06","lon":"22.62"}])
        for u, t in ((URL_DRIVES, DRIVES), (URL_LUBLIN_YEAR, year), (URL_LUBLIN_NOW, now)): aioclient_mock.get(u, **({"status":503} if u in bad else {"text":t}))
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        web(bad=(URL_LUBLIN_YEAR,)); assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
        rd = e.runtime_data; assert rd.data.drives_error == ["RCKiK Lublin, plan roczny"] and sent == []
        async def tick():
            rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True)
        web(); n0 = aioclient_mock.call_count; await tick()
        assert rd.data.drives_error == [] and sent == [] and aioclient_mock.call_count - n0 == 3  # zapasy, plan, jedna wieś
        n0 = aioclient_mock.call_count; await tick(); assert aioclient_mock.call_count - n0 == 1  # reszta jest świeża
        extra = YEAR.replace("</table>", "<tr><td>6</td><td>Zakrzówek</td><td>Dom</td><td>ambulans</td><td>02.02</td><td>1</td><td>9-13</td></tr><tr><td>7</td><td>Mała Wieś</td><td>OSP</td><td>ambulans</td><td>03.02</td><td>1</td><td>9-13</td></tr></table>")
        web(year=extra); rd._fetched.clear(); await tick()
        assert len(sent) == 2 and "Zakrzówek" in sent[0] and "Mała Wieś" in sent[1], sent
        hass.config_entries.async_update_entry(e, options={**e.options, "distance":60}); await hass.async_block_till_done(wait_background_tasks=True)
        assert len(sent) == 2 and len(e.runtime_data.data.drives) > 0
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_form_and_fuel_start(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE}); e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
    n = aioclient_mock.call_count; assert n == 5
    freezer.move_to("2027-01-01 23:00:05+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done()
    assert hass.states.get("date.krwiodawca_jan_form_date").state == "2027-01-02"
    await hass.config_entries.async_reload(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True); assert aioclient_mock.call_count == n
    assert await hass.config_entries.async_unload(e.entry_id)

def test_station_parsing():
    pts = SN.parse_points(points()); near = SN.nearby(pts, 51.10, 22.5, 60)
    assert [(p["city"], p["distance"]) for p in near] == [("Lublin",17),("Puławy",51)][:len(near)] and SN.nearby(pts, 51.10, 22.5, 5)[0]["city"] == "Lublin"
    hq, pl = pts[0], pts[1]
    assert hq["phone"] == "81 442 10 40" and hq["hours"][0]["godziny"][5] == "sobota: 7:30 - 13:30" and len(hq["hours"][0]["godziny"]) == 6
    assert SN.hours_on(hq, d(2027,1,2)) == ["Godziny rejestracji dawców: 7:30 - 13:30"] and SN.hours_on(hq, d(2027,1,3)) == []
    assert SN.hours_on(pl, d(2027,1,13)) == ["Godziny rejestracji dawców: 7:30 - 11:00"] and SN.hours_on(pl, d(2027,1,2)) == []
    n = SN.parse_notices(LUBLIN_CHANGES % "", hq, T); assert [(x.day, x.closed) for x in n] == [(d(2027,1,2), True)] and n[0].text == "02.01.2027 r. (sobota) Siedziba będzie nieczynna"
    n = SN.parse_notices(LUBLIN_CHANGES % "", pl, T); assert [x.day for x in n] == [d(2027,1,17)]
    assert SN.follow(LUBLIN_HOME, "https://www.rckik.lublin.pl/") == ["https://www.rckik.lublin.pl/aktualne-zmiany-organizacji-pracy-ot.html"] and SN.parse_notices(LUBLIN_HOME, hq, T) == []
    g = lambda t: [(x.day, x.closed) for x in SN.parse_notices(f"<main><p>{t}</p></main>", hq, T)]
    assert g("W dniu 6 stycznia centrum będzie nieczynne dla dawców") == [(d(2027,1,6), True)] and g("Z powodu awarii systemu rejestracja jest wstrzymana") == [(None, False)]
    assert g("Od 04.01 godziny rejestracji 7:00 - 15:00") == [(d(2027,1,4), False)] and g("Zapraszamy do oddawania krwi 10.01.2027 w Lublinie") == []
    with pytest.raises(ValueError): SN.parse_points("<p>")

def test_loyalty():
    P = LO.parse_program
    assert P("<p>Program lojalnościowy 2022-2026</p>") is None and P("<p>W 2027 roku planujemy kolejną edycję Programu lojalnościowego od 1 marca 2027</p>") is None
    assert P("<p>Zapewnienie samowystarczalności na lata 2027-2032</p>") is None
    x = P("<h3>Program lojalnościowy 2027-2032</h3><p>od dnia 15 marca 2027 r rozpoczynamy nową edycję programu</p><p><b>Oddanie krwi pełnej</b> – 5 kropelek – mężczyźni, 7 kropelek – kobiety</p><p>Oddanie osocza – 2 kropelki</p>")
    assert x["start"] == "2027-03-15" and (x["rules"][MALE], x["rules"][FEMALE], x["rules"][PLASMA], x["rules"][PLATELETS]) == (5,7,2,4)

async def test_station_and_drops(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    sent=[]; hass.services.async_register("notify","tel",callback(lambda c: sent.append((c.data["title"], c.data["message"]))))
    p0 = SN.nearby(SN.parse_points(points()), 51.10, 22.5, 40)[0]
    e = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"station":p0,"events":["station_change"],"notify":["tel"]}); e.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        mock(aioclient_mock); assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
        rd = e.runtime_data; S = lambda: hass.states.get("sensor.krwiodawca_station")
        assert S().state == "holiday" and S().attributes["adres"].startswith("ul. Żołnierzy") and S().attributes["zmiany"][0]["nieczynne"] and S().attributes["telefon"] == "81 442 10 40"
        assert S().attributes["jutro"] == ["Nieczynna"] and "Święto" in S().attributes["dziś"][0]
        assert len(sent) == 1 and "nieczynna" in sent[0][1]
        assert S().attributes["profile"] == {"facebook":"https://www.facebook.com/RCKiKLublin","x":"https://x.com/rckik_test"}
        O = hass.config_entries.options; f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"links"})
        f = await O.async_configure(f["flow_id"], {"facebook":"https://evil.example/RCKiK"}); assert f["errors"] == {"facebook":"bad_link"}
        f = await O.async_configure(f["flow_id"], {"facebook":"https://m.facebook.com/InnyProfil/posts/1","x":""}); await hass.async_block_till_done(wait_background_tasks=True); rd = e.runtime_data
        assert S().attributes["profile"] == {"facebook":"https://www.facebook.com/InnyProfil"} and len(sent) == 1
        async def tick():
            rd._station_at = rd._points_at = None; rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True)
        await tick(); assert len(sent) == 1
        aioclient_mock.clear_requests(); base(aioclient_mock, points=points("81 000 00 00"), extra="<div>- 05.01.2027 r. awaria, rejestracja dawców od 9.00</div>"); aioclient_mock.get(URL_STOCK, text=stock())
        for u, t in ((URL_DRIVES, DRIVES), (URL_LUBLIN_YEAR, YEAR), (URL_LUBLIN_NOW, NOW)): aioclient_mock.get(u, text=t)
        await tick(); assert len(sent) == 3 and "81 000 00 00" in sent[1][1] and "awaria" in sent[2][1] and "nieczynna" not in sent[2][1], sent
        freezer.move_to("2027-01-02 08:00:00+00:00"); await tick(); assert S().state == "closed"
        freezer.move_to("2027-01-04 08:00:00+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done(wait_background_tasks=True)
        assert sent[-1][0].startswith("Jutro zmiana") and S().state == "normal"
    assert await hass.config_entries.async_unload(e.entry_id)
    sent.clear(); hass.states.async_remove("x"); j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"notify":["tel"],"invited":6}); j.add_to_hass(hass)
    assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True); dd = j.runtime_data
    await dd.async_put(D(d(2027,1,4),WHOLE,450)); await hass.async_block_till_done(); K = lambda: hass.states.get("sensor.krwiodawca_jan_drops")
    assert K().state == "0"; sent.clear()
    aioclient_mock.clear_requests(); base(aioclient_mock, program="<h3>Program lojalnościowy 2027-2032</h3>"); await dd.async_check_program(); await hass.async_block_till_done()
    assert K().state == "8" and K().attributes["liczone_od"] == "2027-01-04" and [x[0] for x in sent] == ["Kropelki wróciły!"]
    await dd.async_check_program(); await hass.async_block_till_done(); assert len(sent) == 1
    assert await hass.config_entries.async_unload(j.entry_id)

async def test_period(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-10 12:00:00+00:00"); F = hass.config_entries.flow; O = hass.config_entries.options
    async def donor(name, **extra):
        f = await F.async_init(DOMAIN, context={"source":"user"}); f = await F.async_configure(f["flow_id"], {"next_step_id":"donor"}); f = await F.async_configure(f["flow_id"], {"name":name,"sex":FEMALE})
        assert f["step_id"] == "period"; f = await F.async_configure(f["flow_id"], extra); await hass.async_block_till_done(wait_background_tasks=True); return f["result"]
    async def off(e): assert await hass.config_entries.async_unload(e.entry_id)
    e = await donor("Ewa", period_info=False); assert hass.states.get("sensor.krwiodawca_ewa_period") is None and hass.states.get("switch.krwiodawca_ewa_period_now") is None; await off(e)
    e = await donor("Ala", period_info=True); S = lambda n="ala": hass.states.get(f"sensor.krwiodawca_{n}_period")
    assert S().state == "none" and S().attributes["przypomnienie"] is None
    sw = {"entity_id":"switch.krwiodawca_ala_period_now"}
    await hass.services.async_call("switch","turn_on",sw,blocking=True); assert S().state == "now" and "3 dni" in S().attributes["przypomnienie"]
    freezer.move_to("2027-01-12 12:00:00+00:00"); await hass.services.async_call("switch","turn_off",sw,blocking=True); assert S().state == "after" and "16.01.2027" in S().attributes["przypomnienie"]
    freezer.move_to("2027-01-15 23:00:05+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done(); assert S().state == "none"; await off(e)
    hass.states.async_set("sensor.cykl","period"); e = await donor("Ola", period_info=True, period_entity="sensor.cykl"); assert S("ola").state == "now" and hass.states.get("switch.krwiodawca_ola_period_now").state == "off"
    hass.states.async_set("sensor.cykl","neutral"); await hass.async_block_till_done(); assert S("ola").state == "after"
    hass.states.async_set("sensor.cykl","pregnant"); await hass.async_block_till_done(); assert S("ola").state == "pregnancy" and "6 miesięcy" in S("ola").attributes["przypomnienie"]
    hass.states.async_remove("sensor.cykl"); await hass.async_block_till_done(); assert S("ola").state == "after"  # czujnik zniknął, a dodatek działa dalej
    sw = {"entity_id":"switch.krwiodawca_ola_period_now"}; await hass.services.async_call("switch","turn_on",sw,blocking=True); assert S("ola").state == "now"
    await hass.services.async_call("switch","turn_off",sw,blocking=True); assert S("ola").state == "after"
    f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"settings"}); f = await O.async_configure(f["flow_id"], {"sex":FEMALE}); assert f["step_id"] == "period"
    f = await O.async_configure(f["flow_id"], {"period_info":False}); await hass.async_block_till_done(wait_background_tasks=True); assert S("ola") is None; await off(e)

def test_guide():
    w, m = rules.guide(FEMALE), rules.guide(MALE); j = lambda g: " ".join(sum(g.values(), []))
    assert "12,5" in j(w) and "13,5" in j(m) and "najwyżej 4 razy" in j(w) and "najwyżej 6 razy" in j(m) and "24 tygodni" in j(w) and "16 tygodni" in j(m) and m["dodatkowo"] == []

async def test_broken_page_does_not_stop_the_rest(hass, aioclient_mock, freezer, caplog):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00"); mock(aioclient_mock)
    p0 = SN.nearby(SN.parse_points(points()), 51.10, 22.5, 40)[0]
    e = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"station":p0,"events":["new_drive"]}); e.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0), patch("custom_components.krwiodawca.station.parse_notices", side_effect=KeyError("x")), patch("custom_components.krwiodawca.parsers.parse_lublin_now", side_effect=AttributeError("y")):
        assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
    assert int(hass.states.get("sensor.krwiodawca_drives").state) > 0 and hass.states.get("sensor.krwiodawca_stock_lublin").state == MEDIUM
    assert e.runtime_data.data.drives_error == ["RCKiK Lublin, bieżące"]; caplog.clear()
    # szerszy zasięg = więcej centrów, ale żadnych rzekomo nowych akcji
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        hass.config_entries.async_update_entry(e, options={**e.options, "distance":280}); await hass.async_block_till_done(wait_background_tasks=True)
        assert "Jarosław" in [x.town for x in e.runtime_data.data.drives] and "krwiodawca" not in str(hass.data.get("persistent_notification", {}))
    assert await hass.config_entries.async_unload(e.entry_id)

def test_csv():
    don = [D(d(2026,1,2),WHOLE,450,place="=1+1"), D(d(2026,3,2),COMBO,250,1.5,"Łęczna",plasma_ml=200), D(d(2027,5,1),WHOLE,450,planned=True)]
    raw = EX.to_csv(don, T); back = EX.from_csv(raw, T)
    assert b"'=1+1" in raw and [(x.day,x.kind,x.ml,x.plasma_ml,x.doses,x.place) for x in back] == [(x.day,x.kind,x.ml,x.plasma_ml,x.doses,x.place) for x in don[:2]] and EX.merge(don, back) == []
    own = EX.from_csv("Data,Rodzaj,Ilość_ml\n5.02.2025,Krew,450 ml\n\n06.03.2025,Osocze,600\n".encode("cp1250"), T); assert [(x.day, x.kind, x.ml) for x in own] == [(d(2025,2,5),WHOLE,450),(d(2025,3,6),PLASMA,600)]
    for bad in ("", "a;b\n1;2", "data;rodzaj;ilość_ml\n2030-01-01;krew;450", "data;rodzaj;ilość_ml\n2026-01-01;mleko;450", "data;rodzaj;ilość_ml\n2026-01-01;krew;99999"):
        with pytest.raises(ValueError): EX.from_csv(bad.encode(), T)
    assert EX.report("Zażółć 🩸", MALE, "0-", 1, don * 60, datetime(2027,1,1)).startswith(b"%PDF-1.7") and EX.report("A", FEMALE, None, 0, [], datetime(2027,1,1))

async def test_export_plan_backup(hass, aioclient_mock, freezer, hass_client_no_auth, tmp_path):
    from contextlib import contextmanager
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00"); mock(aioclient_mock); hass.config.config_dir = str(tmp_path)
    o = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40}); o.add_to_hass(hass)
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"blood_group":"0-"}); j.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
    dd = j.runtime_data; st = lambda e: hass.states.get(e); B = lambda b: hass.services.async_call("button","press",{"entity_id":f"button.krwiodawca_jan_{b}"},blocking=True)
    assert st("sensor.krwiodawca_jan_benefits").state == "0" and st("sensor.krwiodawca_jan_benefits").attributes["dostępne"] == []
    opts = st("select.krwiodawca_jan_drive").attributes["options"]; assert len(opts) == 4 and opts[0].startswith("31.01 Świdnik"), opts
    with pytest.raises(Exception): await B("plan")
    await dd.async_put(D(d(2026,12,20),WHOLE,450))
    await hass.services.async_call("select","select_option",{"entity_id":"select.krwiodawca_jan_drive","option":opts[1]},blocking=True)
    later = st("select.krwiodawca_jan_drive").attributes["options"]; assert later == opts[1:]  # akcja w czasie przerwy znika z listy
    await hass.services.async_call("select","select_option",{"entity_id":"select.krwiodawca_jan_drive","option":opts[1]},blocking=True); await B("plan"); await hass.async_block_till_done()
    assert st("sensor.krwiodawca_jan_planned").state == "2027-03-21" and "Piotrków Drugi" in st("sensor.krwiodawca_jan_planned").attributes["miejsce"]
    await B("cancel_plan"); await hass.async_block_till_done(); assert st("sensor.krwiodawca_jan_planned").state == "unknown"
    await B("export"); note = next(v for k, v in hass.data["persistent_notification"].items() if k.endswith("_export"))["message"]
    import re as _re
    web = await hass_client_no_auth(); urls = _re.findall(r"\((/api[^)]+)\)", note); assert len(urls) == 2
    res = await web.get(urls[0]); body = await res.read(); assert res.status == 200 and body.startswith(b"%PDF") and "donacje-jan" in res.headers["Content-Disposition"]
    res = await web.get(urls[1]); csvraw = await res.read(); assert "krew pełna;450" in csvraw.decode("utf-8-sig")
    assert (await web.get(urls[0].split("?")[0])).status == 401
    O = hass.config_entries.options; f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"export"}); assert f["reason"] == "exported" and "authSig" in f["description_placeholders"]["pdf"]
    @contextmanager
    def upload(h, i): yield tmp_path / i
    (tmp_path/"ok").write_bytes(csvraw + "2025-05-05;osocze;600;;1;Lublin\r\n".encode()); (tmp_path/"zly").write_text("x")
    with patch("custom_components.krwiodawca.config_flow.process_uploaded_file", upload):
        f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"import"}); fid = f["flow_id"]
        f = await O.async_configure(fid, {"file":"a"*8+"-"+"b"*4+"-4"+"c"*3+"-a"+"d"*3+"-"+"e"*12}) if False else f
        from homeassistant.helpers import selector as _s
        with patch.object(_s.FileSelector, "__call__", lambda self, v: v):
            f = await O.async_configure(fid, {"file":"zly"}); assert f["errors"] == {"base":"bad_file"}
            f = await O.async_configure(fid, {"file":"ok"}); assert f["reason"] == "imported" and f["description_placeholders"]["count"] == "1"
    assert len(dd.donations) == 2
    f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"remove_donor"}); assert f["description_placeholders"]["count"] == "2"
    f = await O.async_configure(f["flow_id"], {"name":"Ola"}); assert f["errors"] == {"name":"wrong_name"} and hass.config_entries.async_get_entry(j.entry_id)
    f = await O.async_configure(f["flow_id"], {"name":" jan "}); assert f["reason"] == "removed"; await hass.async_block_till_done(); assert hass.config_entries.async_get_entry(j.entry_id) is None
    assert any("Usunięto dawcę" in v["title"] for v in hass.data["persistent_notification"].values())
    files = list((tmp_path/"krwiodawca_kopie").glob("jan-*.csv")); assert len(files) == 1 and len(EX.from_csv(files[0].read_bytes(), T)) == 2
    F = hass.config_entries.flow; f = await F.async_init(DOMAIN, context={"source":"user"}); f = await F.async_configure(f["flow_id"], {"next_step_id":"donor"}); f = await F.async_configure(f["flow_id"], {"name":"Jan","sex":MALE}); assert f["step_id"] == "restore"
    f = await F.async_configure(f["flow_id"], {"restore":True}); await hass.async_block_till_done(wait_background_tasks=True); assert len(f["result"].runtime_data.donations) == 2 and st("sensor.krwiodawca_jan_total").state == "1.05"
    assert await hass.config_entries.async_unload(f["result"].entry_id)
    assert await hass.config_entries.async_unload(o.entry_id)

def test_profiles():
    P = SN.profile
    assert P("https://www.facebook.com/profile.php?id=123") == ("facebook","https://www.facebook.com/profile.php?id=123") and P("https://youtube.com/channel/UCx/videos") == ("youtube","https://www.youtube.com/channel/UCx")
    assert P("https://www.facebook.com/pages/RCKiK/123") == ("facebook","https://www.facebook.com/pages/RCKiK/123")
    for bad in ("https://facebook.com/","https://twitter.com/intent/tweet?x","https://www.youtube.com/watch?v=1","https://facebook.com.evil.pl/x","javascript:alert(1)","https://www.facebook.com/photo.php?id=1"): assert P(bad) is None

async def test_review_fixes(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    p0 = SN.nearby(SN.parse_points(points()), 51.10, 22.5, 40)[0]; sent = []
    hass.services.async_register("notify","tel",callback(lambda c: sent.append((c.data["title"], c.data["data"]["tag"]))))
    # lista akcji na stronie głównej to nie są zmiany w stacji
    front = lambda t: [x.text for x in SN.parse_notices(f"<body><table><tr><td>{t}</td></tr></table></body>", p0, T, True)]
    assert front("17.01.2027 Godziny rejestracji 9.00-13.00 Wilkołaz, akcja w ambulansie") == [] and front("05.01.2027 Kurs dla pielęgniarek, zmiana godzin") == [] and front("17.01.2027 9.00-13.00 Remiza, czynna") == []
    assert len(front("W dniu 05.01.2027 zmiana godzin pracy: 7.00-12.00")) == 1 and len(front("Z powodu awarii rejestracja wstrzymana")) == 1
    mock(aioclient_mock); e = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"station":p0,"events":["station_change"],"notify":["tel"]}); e.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        assert await hass.config_entries.async_setup(e.entry_id); rd = e.runtime_data
        await hass.async_block_till_done(wait_background_tasks=True); assert len(sent) == 1
        # podstrona padła, potem wróciła: komunikat zostaje i nie przychodzi drugi raz
        async def again(**k):
            aioclient_mock.clear_requests(); base(aioclient_mock, points=points("81 1")); aioclient_mock.get(URL_STOCK, **k); rd._station_at = rd._points_at = None; rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True)
        real = SN.follow
        with patch("custom_components.krwiodawca.station.follow", lambda h, b: ["https://www.rckik.lublin.pl/nie-ma"]):
            aioclient_mock.get("https://www.rckik.lublin.pl/nie-ma", status=404); rd._station_at = None; rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True)
        assert rd.station_ok and len(rd.data.notices) == 1 and len(sent) == 1
        # strona z zapasami padła: stacja i akcje działają dalej
        await again(status=500)
        assert hass.states.get("sensor.krwiodawca_stock_lublin").state == "unavailable" and hass.states.get("binary_sensor.krwiodawca_shortage").state == "unavailable"
        assert hass.states.get("sensor.krwiodawca_station").state == "holiday" and int(hass.states.get("sensor.krwiodawca_drives").state) > 0
        assert sent[1][0].startswith("Nowe dane stacji") and sent[1][1] != sent[0][1]
    assert await hass.config_entries.async_unload(e.entry_id)
    sent.clear(); j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"blood_group":"0-","notify":["tel"],"events":["tax_time"]}); j.add_to_hass(hass)
    assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True); dd = j.runtime_data
    x = D(d(2026,12,1),WHOLE,450,place="Lublin"); await dd.async_put(x)
    for day in (18, 19):  # 15 lutego Home Assistant był wyłączony
        freezer.move_to(f"2027-02-{day} 08:00:01+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done()
    assert [t for t, _ in sent] == ["Jan: ulga dla krwiodawcy"]
    O = hass.config_entries.options; f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"history"}); f = await O.async_configure(f["flow_id"], {"donation":x.id})
    await O.async_configure(f["flow_id"], {"day":"2026-12-01","kind":WHOLE,"ml":450}); assert dd.donations[0].place == ""
    f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"settings"}); await O.async_configure(f["flow_id"], {"sex":MALE}); await hass.async_block_till_done(wait_background_tasks=True)
    assert "blood_group" not in j.options
    assert await hass.config_entries.async_unload(j.entry_id)

def test_benefits():
    n = lambda t, v="lubelskie": [x["nazwa"] for x in BE.listing(t, v)]
    assert n("brak donacji") == [] and "Leki" not in n("Honorowy Dawca Krwi") and "Leki" in n("ZHDK III stopnia") and "Kolej" not in n("ZHDK II stopnia")
    assert {"Kolej","Komunikacja miejska w Lublinie"} <= set(n("ZHDK I stopnia")) and "Kolej" not in n("ZHDK I stopnia","śląskie") and "Komunikacja miejska" in n("ZHDK I stopnia","śląskie")
    assert BE.unlocked("ZHDK II stopnia","ZHDK I stopnia","lubelskie") == ["Komunikacja miejska w Lublinie","Kolej"] and set(BE.RAIL) <= set(VOIVODESHIPS) and BE.listing("x", None) == []
    assert all(rules.badge(s, n)["title"] in BE.TITLES for s in (MALE, FEMALE) for n in (1,7,13,19,25))

async def test_review_second(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00"); mock(aioclient_mock, stock("critical.svg")); sent = []
    hass.services.async_register("notify","tel",callback(lambda c: sent.append((c.data["title"], c.data["message"]))))
    o = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"events":["shortage","shortage_end"],"notify":["tel"],"groups":["0-"]}); o.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        assert await hass.config_entries.async_setup(o.entry_id); await hass.async_block_till_done(wait_background_tasks=True); rd = o.runtime_data
        assert rd._saved["alerts"] and sent == []
        # stary odczyt i zmiana obserwowanych grup to nie poprawa zapasów
        with patch("custom_components.krwiodawca.coordinator.STALE_AFTER", timedelta(days=-9999)):
            rd._stock_at = None; await rd.async_refresh(); await hass.async_block_till_done(wait_background_tasks=True); assert rd.data.shortages == [] and rd._saved["alerts"] and sent == []
        hass.config_entries.async_update_entry(o, options={**o.options, "groups":["AB+"]}); await hass.async_block_till_done(wait_background_tasks=True); rd = o.runtime_data
        assert sent == [] and rd._saved["alerts_scope"][2] == ["AB+"]
    O = lambda **k: {"sex":MALE,"notify":["tel"],"events":["unlocked","plan_tomorrow","loyalty_new"],**k}
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options=O()); j.add_to_hass(hass)
    assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True); dd = j.runtime_data; st = hass.states.get
    press = lambda b: hass.services.async_call("button","press",{"entity_id":f"button.krwiodawca_jan_{b}"},blocking=True)
    assert sent == []
    # plan na dziś i zapis prawdziwej donacji z formularza: plan znika, donacja jest jedna
    await dd.async_put(D(d(2027,1,1),WHOLE,450,planned=True)); assert sent == []
    await press("save"); assert dd.planned is None and len(dd.donations) == 1 and [t for t, _ in sent] == ["Jan: odblokowane zniżki"]
    with pytest.raises(Exception, match="już zapisana"): await press("save")
    await dd.async_put(D(d(2026,6,1),WHOLE,450)); assert len(sent) == 1 and len(dd.donations) == 2
    # zaległy plan: jedno pytanie
    await dd.async_put(D(d(2027,3,1),WHOLE,450)); sent.clear()
    for day in (2, 3, 4):
        freezer.move_to(f"2027-03-0{day} 08:00:01+00:00"); async_fire_time_changed(hass); await hass.async_block_till_done()
    assert [t for t, _ in sent] == ["Jan: czy donacja się odbyła?"]
    await press("confirm"); sent.clear()
    # starszy zegar nie kasuje nowszego powiadomienia z linkami
    note = lambda: [k for k in hass.data["persistent_notification"] if k.endswith("_export")]
    await press("export"); freezer.tick(600); async_fire_time_changed(hass); await hass.async_block_till_done(); await press("export")
    freezer.tick(400); async_fire_time_changed(hass); await hass.async_block_till_done(); assert note()
    freezer.tick(600); async_fire_time_changed(hass); await hass.async_block_till_done(); assert not note()
    # edycja kropelek z przyszłą datą
    aioclient_mock.clear_requests(); base(aioclient_mock, program="<p>Nowa edycja programu lojalnościowego od 01.09.2027 w całym kraju</p>"); await dd.async_check_program(); await hass.async_block_till_done(); a = st("sensor.krwiodawca_jan_drops").attributes
    assert [t for t, _ in sent] == ["Kropelki wracają!"] and a["program_trwa"] is False and "rusza 01.09.2027" in a["program"] and st("sensor.krwiodawca_jan_drops").state == "0"
    # litry wpisane w ustawieniach też odblokowują
    sent.clear(); hass.config_entries.async_update_entry(j, options=O(earlier_litres=18)) ; await hass.async_block_till_done(wait_background_tasks=True)
    assert len(sent) == 1 and "Kolej" in sent[0][1] and "Komunikacja miejska w Lublinie" in sent[0][1] and "MOL: do 20" in sent[0][1], sent
    assert await hass.config_entries.async_reload(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True); assert len(sent) == 1
    assert await hass.config_entries.async_unload(j.entry_id) and await hass.config_entries.async_unload(o.entry_id)

async def test_points_page_down(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-01 20:30:00+00:00")
    pts = SN.parse_points(points()); mine = next(p for p in SN.builtin() if p["city"] == "Lublin")
    assert mine["id"] == pts[0]["id"] and len(SN.hours_on(mine, d(2027,1,5))) == 1
    w = next(p for p in SN.builtin() if p["city"] == "Warszawa"); same = SN.same_point(pts, w); assert same["address"].startswith("ul. Saska") and same["id"] == w["id"] and "builtin" not in same and "Warszawa (" in SN.label({**w, "distance": 5})
    def down():
        mock(aioclient_mock); aioclient_mock.clear_requests()
        for u, t in ((URL_STOCK, stock()), (URL_DRIVES, DRIVES), (URL_LUBLIN_YEAR, YEAR), (URL_LUBLIN_NOW, NOW), ("https://www.rckik.lublin.pl/", LUBLIN_HOME), ("https://www.rckik.lublin.pl/aktualne-zmiany-organizacji-pracy-ot.html", LUBLIN_CHANGES % "")): aioclient_mock.get(u, text=t)
        aioclient_mock.get(URL_GEOCODE, json=[hit("Przykładów","gmina Przykładowa","powiat lubelski",51.10,22.5)]); aioclient_mock.get(SN.URL_POINTS, exc=ClientError("certyfikat"))
    down(); F = hass.config_entries.flow
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        f = await F.async_init(DOMAIN, context={"source":"user"}); f = await F.async_configure(f["flow_id"], {"next_step_id":"region"}); f = await F.async_configure(f["flow_id"], {"town":"Przykładów","distance":40})
        assert f["step_id"] == "station"; f = await F.async_configure(f["flow_id"], {"station": mine["id"]}); await hass.async_block_till_done(wait_background_tasks=True)
        a = hass.states.get("sensor.krwiodawca_station"); assert a.state != "unknown" and "81 442 10 40" in str(a.attributes) and "Niepodległej 8" in str(a.attributes)
        assert await hass.config_entries.async_unload(f["result"].entry_id)

def test_holidays_and_profile():
    assert all(SN.holiday(x) for x in (d(2027,1,1), d(2027,3,28), d(2027,3,29), d(2027,5,27), d(2026,4,6), d(2026,6,4), d(2026,12,24))) and not any(SN.holiday(x) for x in (d(2027,1,2), d(2027,1,4), d(2027,5,28)))
    p = SN.parse_points(points())[0]; assert "Święto" in SN.hours_on(p, d(2027,1,6))[0] and SN.hours_on(p, d(2027,1,2), True) == ["Nieczynna"] and "7:00 - 17:00" in SN.hours_on(p, d(2027,1,5))[0]
    own = "https://www.facebook.com/pages/Regionalne-Centrum-Krwiodawstwa-i-Krwiolecznictwa-w-Lublinie/349535925141917"
    assert SN.social(f'<a href="https://pl-pl.facebook.com/wChlebaku"></a><div class="fb-like-box" data-href="{own}"></div>') == {"facebook": own}
    assert SN.social('<a href="https://www.facebook.com/abc"></a>') == {"facebook": "https://www.facebook.com/abc"}

def test_program_sources():
    import json, pathlib
    from custom_components.krwiodawca.const import VERSION
    assert json.loads((pathlib.Path(LO.__file__).parent/"manifest.json").read_text())["version"] == VERSION
    menu = lambda y: f'<ul><li><a href="http://www.rckik.lublin.pl/program-lojaln-{y}.html">PROGRAM LOJALNOŚCIOWY {y}</a></li></ul><p>Od 04.01.2027 zmiana godzin. Edycja konkursu 2027-2028</p>'
    B = "https://www.rckik.lublin.pl/"; P = LO.parse_program
    assert P(menu("2021-2026"), True) is None and P(menu("2027-2032"), True)["exact"] is False
    assert LO.link(menu("2027-2032"), B) == B + "program-lojaln-2027-2032.html" and LO.link('<a href="https://inna.pl/x">Program lojalnościowy</a>', B) is None
    x = P('<h1>PROGRAM LOJALNOŚCIOWY 2027-2032</h1><p>nowej edycji programu. START PROGRAMU: 23.02.2027 r.</p>'); assert (x["start"], x["exact"]) == ("2027-02-23", True)
    assert P('<h1>PROGRAM LOJALNOŚCIOWY 2021-2026</h1><p>START PROGRAMU: 23.05.2022 r.</p>') is None

async def test_program_from_station_and_script(hass, aioclient_mock, freezer):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-02-10 20:30:00+00:00"); mock(aioclient_mock); sent = []
    for dom, name in (("script","telefon_jan"), ("notify","tel")): hass.services.async_register(dom, name, callback(lambda c: sent.append((c.domain, c.data["title"]))))
    async def broken(call): raise HomeAssistantError("telefon wyłączony")
    hass.services.async_register("notify","zly",broken)
    p0 = SN.nearby(SN.parse_points(points()), 51.10, 22.5, 40)[0]
    o = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"station":p0,"events":[]}); o.add_to_hass(hass)
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"notify":["notify.zly","script.telefon_jan","script.brak"],"events":["loyalty_new"]}); j.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        assert await hass.config_entries.async_setup(o.entry_id); await hass.async_block_till_done(wait_background_tasks=True); dd = j.runtime_data
        await dd.async_check_program(); assert dd.program["found"] is None and dd.program["sources"][0] == "www.rckik.lublin.pl" and len(dd.program["sources"]) == 5
        # jedno źródło pada, a świeżo sprawdzone nie są pobierane od nowa
        n = aioclient_mock.call_count; await dd.async_check_web(); assert aioclient_mock.call_count == n
        aioclient_mock.clear_requests()
        aioclient_mock.get("https://www.rckik.lublin.pl/", text='<a href="/program-lojaln-2027-2032.html">PROGRAM LOJALNOŚCIOWY 2027-2032</a>'); aioclient_mock.get("https://www.rckik.lublin.pl/program-lojaln-2027-2032.html", text="<h1>PROGRAM LOJALNOŚCIOWY 2027-2032</h1><p>nowa edycja, START PROGRAMU: 01.02.2027 r.</p>")
        for u in (*LO.PAGES, FU.URL_FUEL): aioclient_mock.get(u, exc=ClientError("certyfikat"))
        await dd.async_check_program(); await hass.async_block_till_done()
        assert dd.program["found"]["start"] == "2027-02-01" and sent == [("script", "Kropelki wróciły!")]
        a = hass.states.get("sensor.krwiodawca_jan_drops").attributes; assert a["program_trwa"] and a["więcej"] == "https://www.rckik.lublin.pl/"
        # nieudane paliwo ponawia co godzinę
        dd.fuel["ok"] = False; n = aioclient_mock.call_count; await dd.async_check_web(); assert aioclient_mock.call_count == n + 1
        freezer.move_to("2027-05-03 08:00:00+00:00"); rd = o.runtime_data; rd.async_update_listeners(); assert hass.states.get("sensor.krwiodawca_station").state == "holiday"
    assert await hass.config_entries.async_unload(j.entry_id) and await hass.config_entries.async_unload(o.entry_id)

class FakeSMTP:
    """Udaje serwer poczty: pamięta wiadomości i odrzuca złe hasło."""
    sent, logins, fail = [], [], None
    def __init__(self, host, port, timeout, context): self.host = host; assert port == 465 and context and timeout
    def __enter__(self):
        if FakeSMTP.fail: raise FakeSMTP.fail
        return self
    def __exit__(self, *a): pass
    def login(self, user, password):
        FakeSMTP.logins.append((self.host, user))
        if password != "dobre": raise smtplib.SMTPAuthenticationError(535, b"zle haslo")
    def send_message(self, message): FakeSMTP.sent.append(message)

async def test_mail(hass, aioclient_mock, freezer, caplog):
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-04 20:30:00+00:00"); hass.config.config_dir = "/nie-ma"
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], None; done = lambda: hass.async_block_till_done(wait_background_tasks=True)
    assert MA.server_for("Jan@WP.pl") == "smtp.wp.pl" and MA.server_for("jan@example.com") is None
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"events":["praise"]}); j.add_to_hass(hass); assert await hass.config_entries.async_setup(j.entry_id); await done()
    press = lambda: hass.services.async_call("button","press",{"entity_id":"button.krwiodawca_jan_email_report"},blocking=True)
    F, O = hass.config_entries.flow, hass.config_entries.options; N = {"events":["praise"],"notify":[],"in_ha":False,"time":"09:00:00"}
    with patch("smtplib.SMTP_SSL", FakeSMTP):
        with pytest.raises(Exception, match="Wpisz adres"): await press()
        async def notifications(**k):
            f = await O.async_init(j.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"notifications"}); return await O.async_configure(f["flow_id"], {**N, **k})
        assert (await notifications(email=["jan@wp.pl"]))["errors"] == {"email":"no_mail"}
        f = await F.async_init(DOMAIN, context={"source":"user"}); f = await F.async_configure(f["flow_id"], {"next_step_id":"mail"}); conf = lambda e, p="dobre", **k: F.async_configure(f["flow_id"], {"email":e,"password":p,"server":{"port":465,"security":"ssl",**k}})
        assert (await conf("bez-malpy"))["errors"] == {"email":"bad_email"} and (await conf("jan@example.com"))["errors"] == {"base":"unknown_server"} and (await conf("jan@wp.pl","zle"))["errors"] == {"password":"invalid_auth"}
        FakeSMTP.fail = TimeoutError(); assert (await conf("jan@wp.pl"))["errors"] == {"base":"cannot_connect"}; FakeSMTP.fail = None
        r = await conf("jan@wp.pl"); assert r["type"] == "create_entry" and FakeSMTP.sent[0]["To"] == "jan@wp.pl" and FakeSMTP.logins[-1] == ("smtp.wp.pl","jan@wp.pl"); await done()
        acc = r["result"]; assert acc.state.value == "loaded" and not acc.supports_options
        assert (await notifications(email=["zly adres"]))["errors"] == {"email":"bad_email"}
        assert (await notifications(email=[" jan@wp.pl ", "", "ola@example.com"]))["type"] == "create_entry"; await done(); assert j.options["email"] == ["jan@wp.pl","ola@example.com"]
        FakeSMTP.sent.clear(); await j.runtime_data.async_put(D(d(2027,1,4),WHOLE,450)); await done()
        assert [(m["To"], m["Subject"]) for m in FakeSMTP.sent] == [("jan@wp.pl","Brawo, Jan!"),("ola@example.com","Brawo, Jan!")] and "Home Assistant" in FakeSMTP.sent[0].get_content()
        FakeSMTP.sent.clear(); await press(); m = FakeSMTP.sent[0]; files = {a.get_filename(): a.get_payload(decode=True) for a in m.iter_attachments()}
        assert set(files) == {"donacje-jan-2027-01-04.pdf","donacje-jan-2027-01-04.csv"} and files["donacje-jan-2027-01-04.pdf"].startswith(b"%PDF") and "krew pełna;450" in files["donacje-jan-2027-01-04.csv"].decode("utf-8-sig")
        # awaria poczty nie przerywa zapisu donacji i nie zdradza hasła
        FakeSMTP.fail = OSError("dobre"); await j.runtime_data.async_put(D(d(2027,1,3),PLASMA,600)); await done(); assert len(j.runtime_data.donations) == 2 and "Nie udało się wysłać e-maila: OSError" in caplog.text
        with pytest.raises(Exception, match="Nie udało się wysłać"): await press()
        FakeSMTP.fail = None
        f = await F.async_init(DOMAIN, context={"source":"reconfigure","entry_id":acc.entry_id}); f = await F.async_configure(f["flow_id"], {"email":"jan@wp.pl","server":{"port":465,"security":"ssl"}}); assert f["reason"] == "reconfigure_successful" and acc.data["password"] == "dobre"; await done()
        assert "dobre" not in caplog.text.replace("OSError: dobre","")
    assert await hass.config_entries.async_unload(acc.entry_id) and await hass.config_entries.async_unload(j.entry_id)

def test_web_addresses():
    from custom_components.krwiodawca.web import public, safe
    assert all(public(u) for u in ("https://krew.info/zapasy/", "http://www.rckik.lublin.pl/a.html", "https://xn--d-8ya.pl:443/"))
    bad = ("http://192.168.1.1/", "http://127.0.0.1:8123/", "http://127.1/", "http://0x7f.1/", "http://2130706433/", "http://[::1]/", "http://homeassistant.local/", "http://router/", "http://supervisor/core", "file:///etc/passwd", "ftp://a.pl/", "https://a.pl:8123/", "https://user@a.pl/", "https://dom.ts.net/", "", "http://[zle")
    assert not [u for u in bad if public(u)] and safe("javascript:alert(1)") == "" == safe(" data:text/html,x") and safe("https://a.pl") == "https://a.pl"

async def test_web_limits(hass, aioclient_mock, socket_enabled):
    """Prawdziwy serwer: przekierowanie do sieci domowej i za duża strona."""
    from aiohttp import web as aioweb
    from aiohttp.test_utils import TestServer
    from custom_components.krwiodawca import web as W
    async def big(r): return aioweb.Response(body=b"a" * 3000)
    async def hop(r): return aioweb.Response(status=302, headers={"Location": "http://192.168.1.1/admin"})
    async def loop(r): return aioweb.Response(status=302, headers={"Location": "/loop"})
    async def ok(r): return aioweb.Response(body="zażółć".encode("iso-8859-2"), headers={"Content-Type": "text/html; charset=iso-8859-2"})
    async def start(r): return aioweb.Response(status=301, headers={"Location": "/ok"})
    app = aioweb.Application(); [app.router.add_get(p, h) for p, h in (("/big",big),("/hop",hop),("/loop",loop),("/ok",ok),("/start",start))]
    import aiohttp
    async with TestServer(app) as server, aiohttp.ClientSession() as session:
        real = W.public; seen = []
        def local(u): seen.append(u); return u.startswith(str(server.make_url("/"))) or real(u)
        with patch.object(W, "public", local), patch.object(W, "async_get_clientsession", lambda h: session), patch.object(W, "MAX_BYTES", 2000):
            get = lambda p: W.async_get_text(hass, str(server.make_url(p)))
            assert await get("/start") == "zażółć"
            for p, why in (("/big","za duża"),("/hop","niedozwolony"),("/loop","przekierowań")):
                with pytest.raises(ClientError, match=why): await get(p)
            assert "http://192.168.1.1/admin" in seen

async def test_phone_commands_blocked(hass):
    from custom_components.krwiodawca.notifier import Notifier
    sent = []; hass.services.async_register("notify","tel",callback(lambda c: sent.append(c.data["message"])))
    e = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"notify":["tel"],"events":["centre_message"]}); e.add_to_hass(hass)
    for m in ("command_webview", " clear_notification", "TTS", "Commandos oddaje krew"): await Notifier(hass, e, []).send("centre_message", "x", m)
    await hass.async_block_till_done(); assert sent == ["Treść: command_webview", "Treść:  clear_notification", "Treść: TTS", "Commandos oddaje krew"]

def test_hostile_pages_are_fast():
    """Złośliwa strona nie może zablokować Home Assistant zbyt wolnym wyszukiwaniem."""
    import time
    from custom_components.krwiodawca.web import too_deep
    assert not too_deep("<div><p>x</p></div>" * 50_000)
    p0 = SN.parse_points(points())[0]
    for seed in ("1 ", "1.1.", "edycja 2027 ", "od 1.1.2027 ", "godziny zmian ", "krwi pełnej 5 kropel ", "a", "<div>", "<a href=x>program lojalnościowy"):
        html = "<body>" + seed * (200_000 // len(seed)); start = time.perf_counter()
        if too_deep(html):
            assert "<" in seed and time.perf_counter() - start < 1; continue
        for job in (lambda: LO.parse_program(html), lambda: LO.link(html, "https://a.pl/"), lambda: SN.parse_notices(html, p0, T), lambda: SN.follow(html, "https://a.pl/"), lambda: SN.social(html), lambda: FU.parse_fuel(html)):
            try: job()
            except (ValueError, RecursionError): pass
        assert time.perf_counter() - start < 12, seed

def test_guide_platelets_after_pregnancy():
    extra = lambda sex: " ".join(rules.guide(sex)["dodatkowo"])
    assert "anty-HLA" in extra(FEMALE) and extra(MALE) == ""
    # odstępy dla osocza i płytek nie zależą od płci
    past = [D(d(2027,1,4), WHOLE, 450)]
    for kind in (PLASMA, PLATELETS): assert rules.next_date(kind, FEMALE, past, d(2027,1,5)) == rules.next_date(kind, MALE, past, d(2027,1,5)) == d(2027,2,1)

def test_badge_conversion_by_date():
    ml = lambda day, kind, v, doses=1, plasma=0: rules.badge_ml(D(day, kind, v, doses=doses, plasma_ml=plasma))
    new, old = d(2024,8,27), d(2024,8,26)
    assert [ml(new, COMBO, 250, 1, 350), ml(new, COMBO, 250, 2, 350), ml(new, PLASMA, 600), ml(new, PLASMA, 601)] == [650, 1200, 200, 250]
    assert [ml(old, COMBO, 250, 1, 350), ml(old, COMBO, 250, 2, 350), ml(old, PLASMA, 600), ml(old, PLATELETS, 250), ml(old, WHOLE, 450)] == [617, 1117, 200, 500, 450]


async def test_dns_pointing_home(hass, aioclient_mock):
    """Publiczna nazwa, która prowadzi do domowego urządzenia, nie zostanie otwarta."""
    from custom_components.krwiodawca import web as W
    aioclient_mock.get("https://podstep.pl/", text="x")
    for ips, why in ((["192.168.1.1"],"niedozwolony"), (["127.0.0.1"],"niedozwolony"), (["100.100.1.1"],"niedozwolony"), (["fe80::1"],"niedozwolony"), (["93.184.216.34","10.0.0.2"],"niedozwolony"), ([],"niedozwolony")):
        with patch.object(W, "resolve", return_value=ips), pytest.raises(ClientError, match=why): await W.async_get_text(hass, "https://podstep.pl/")
    with patch.object(W, "resolve", side_effect=OSError), pytest.raises(ClientError, match="DNS"): await W.async_get_text(hass, "https://podstep.pl/")
    assert await W.async_get_text(hass, "https://podstep.pl/") == "x"
    assert W.decode("ż".encode(), "nie-ma-takiego") == "ż" == W.decode("ż".encode(), "base64") == W.decode("ż".encode(), None)

async def test_unencrypted_mail_only_at_home(hass):
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], None
    acc = {"email":"jan@example.com","password":"dobre","host":"poczta.example.com","port":25,"security":"none"}
    class Plain(FakeSMTP):
        def __init__(self, host, port, timeout): self.host = host
    with patch("smtplib.SMTP", Plain):
        with patch.object(MA, "resolve", return_value=["93.184.216.34"]), pytest.raises(MA.UnencryptedError): MA.send(acc, ["a@example.com"], "x", "y")
        assert not FakeSMTP.logins and not FakeSMTP.sent
        with patch.object(MA, "resolve", return_value=["192.168.1.5"]): MA.send(acc, ["a@example.com"], "x", "y")
        assert len(FakeSMTP.sent) == 1

def test_no_links_from_pages_in_notifications():
    from custom_components.krwiodawca.notifier import plain
    assert plain("[Kliknij](http://zly.pl) <a href=x>") == r"\[Kliknij\](http://zly.pl) \<a href=x>"
    assert plain("Lublin, 9:00-13:00 (sobota)") == "Lublin, 9:00-13:00 (sobota)"

async def test_reload_during_web_check_keeps_history(hass, aioclient_mock, freezer, tmp_path):
    """Stara kopia dawcy, która po przeładowaniu kończy sprawdzać strony, nie może nadpisać historii ani wysłać powiadomień."""
    import asyncio
    (tmp_path / ".storage").mkdir(); hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-04 10:00:00+00:00")
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"events":[]}); j.add_to_hass(hass); assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
    old = j.runtime_data; await old.async_put(D(d(2026,10,1),WHOLE,450)); gate, entered = asyncio.Event(), asyncio.Event()
    async def slow(h, url): entered.set(); await gate.wait(); return fuel_page()
    with patch("custom_components.krwiodawca.donor.async_get_text", slow):
        task = hass.async_create_task(old.async_check_fuel()); await entered.wait()
    assert await hass.config_entries.async_reload(j.entry_id); new = j.runtime_data; assert new is not old
    await new.async_put(D(d(2027,1,4),WHOLE,450)); gate.set(); await task; old.set_amount("whole", 400); await old._save()
    await hass.async_block_till_done(wait_background_tasks=True); from homeassistant.helpers.storage import Store
    assert len((await Store(hass, 1, f"{DOMAIN}.{j.entry_id}").async_load())["donations"]) == 2  # to zostałoby po nagłym wyłączeniu
    assert await hass.config_entries.async_reload(j.entry_id)
    assert [x.day for x in j.runtime_data.donations] == [d(2026,10,1), d(2027,1,4)]
    gone = j.runtime_data; assert await hass.config_entries.async_remove(j.entry_id); await gone._save(); await hass.async_block_till_done(wait_background_tasks=True)
    assert await Store(hass, 1, f"{DOMAIN}.{j.entry_id}").async_load() is None

async def test_how_often_pages_are_read(hass, aioclient_mock, freezer):
    """Zapasy co 3 godziny, po awarii ponownie za godzinę; zniżki i kropelki raz na dobę."""
    freezer.move_to("2027-01-04 06:00:00+00:00"); mock(aioclient_mock)
    r = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.1,"longitude":22.5},"distance":30,"place":{"voivodeship":"lubelskie"},"events":[]}); r.add_to_hass(hass)
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"events":[]}); j.add_to_hass(hass)
    reads = lambda url: sum(1 for c in aioclient_mock.mock_calls if str(c[1]).startswith(url))
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        for e in (r, j):
            if e.state.value == "not_loaded": assert await hass.config_entries.async_setup(e.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True); rd = r.runtime_data
        s0, f0, seen = reads(URL_STOCK), reads(FU.URL_FUEL), []
        async def hour():
            freezer.tick(3601); async_fire_time_changed(hass); await hass.async_block_till_done(wait_background_tasks=True)
        for _ in range(23): await hour(); seen.append(reads(URL_STOCK) - s0)
        assert seen[:7] == [0,0,1,1,1,2,2] and seen[-1] == 7 and reads(FU.URL_FUEL) == f0
        await hour(); assert reads(FU.URL_FUEL) == f0 + 1
        mock(aioclient_mock, "<p>awaria</p>"); rd._stock_at = None; await hour(); assert not rd.last_update_success
        mock(aioclient_mock); await hour(); assert rd.last_update_success
    for e in (r, j): assert await hass.config_entries.async_unload(e.entry_id)

async def test_breaks_after_donation(hass, freezer):
    """Plan w czasie przerwy jest blokowany wszędzie, a odbyta donacja zapisuje się z prośbą o sprawdzenie daty."""
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-02 09:00:00+00:00")
    e = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"events":[]}); e.add_to_hass(hass); assert await hass.config_entries.async_setup(e.entry_id); await hass.async_block_till_done()
    dd = e.runtime_data; notes = lambda: {k.rpartition("_")[2]: v["message"] for k, v in hass.data.get("persistent_notification", {}).items()}
    await dd.async_put(D(d(2026,5,20),WHOLE,450)); await dd.async_put(D(d(2026,12,29),COMBO,260,1,plasma_ml=200)); assert not notes()
    add = lambda day, kind: hass.services.async_call(DOMAIN,"add_donation",{"config_entry_id":e.entry_id,"date":day,"type":kind},blocking=True)
    with pytest.raises(Exception, match="Płytki możesz oddać najwcześniej 12.01.2027"): await add("2027-01-05", PLATELETS)
    dd.form.update(day=d(2027,1,11), kind=COMBO)
    with pytest.raises(Exception, match="12.01.2027"): await hass.services.async_call("button","press",{"entity_id":"button.krwiodawca_jan_save"},blocking=True)
    O = hass.config_entries.options; f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"add"})
    f = await O.async_configure(f["flow_id"], {"day":"2027-01-11","kind":PLASMA,"ml":600}); assert f["errors"] == {"day":"too_soon"} and f["description_placeholders"]["first"] == "12.01.2027" and len(dd.donations) == 2
    f = await O.async_configure(f["flow_id"], {"day":"2027-01-12","kind":PLASMA,"ml":600}); assert f["type"] == "create_entry" and dd.planned.day == d(2027,1,12) and not notes()
    f = await O.async_init(e.entry_id); f = await O.async_configure(f["flow_id"], {"next_step_id":"history"}); f = await O.async_configure(f["flow_id"], {"donation":dd.planned.id})
    f = await O.async_configure(f["flow_id"], {"day":"2027-01-10","kind":PLASMA,"ml":600}); assert f["step_id"] == "edit" and f["errors"] == {"day":"too_soon"} and dd.planned.day == d(2027,1,12)
    # kalendarz: przerwa kończy się dzień przed terminem, a stan encji pokazuje najbliższe wydarzenie
    async def pauses():
        r = await hass.services.async_call("calendar","get_events",{"entity_id":"calendar.krwiodawca_jan_donations","start_date_time":"2026-12-01 00:00:00","end_date_time":"2027-03-31 00:00:00"},blocking=True,return_response=True)
        return [(x["start"],x["end"],x["summary"]) for x in r["calendar.krwiodawca_jan_donations"]["events"] if x["summary"].startswith("Przerwa")]
    assert await pauses() == [("2026-12-30","2027-01-12","Przerwa: osocze, płytki krwi do 11.01")]
    assert not hass.states.get("calendar.krwiodawca_jan_donations").attributes.get("message","").startswith("Przerwa")
    # krew oddana przed planem przesuwa terminy: plan zostaje, ale przychodzi informacja
    freezer.move_to("2027-01-04 15:00:00+00:00"); await dd.async_put(D(d(2027,1,4),WHOLE,450)); assert "01.02.2027" in notes()["plan"] and dd.planned
    assert await pauses() == [("2027-01-05","2027-02-01","Przerwa: osocze, płytki krwi do 31.01"), ("2027-01-05","2027-03-01","Przerwa: krew pełna do 28.02")]
    await dd.async_remove(dd.planned.id); n = len(dd.donations)
    await dd.async_put(D(d(2026,12,28),PLASMA,600)); assert len(dd.donations) == n + 1 and "29.12.2026" in notes()["gap"] and "11.01.2027" in notes()["gap"]
    await dd.async_put(D(d(2027,1,3),PLASMA,600)); assert len(dd.donations) == n + 2 and "03.01.2027" in notes()["gap"] and "12.01.2027" in notes()["gap"]
    assert await hass.config_entries.async_unload(e.entry_id)

async def test_report_card(hass, hass_client_no_auth):
    """Karta rejestruje się sama, jest publiczna i nie ma w niej danych; raport nadal wymaga podpisu."""
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
    from homeassistant.setup import async_setup_component
    from custom_components.krwiodawca.const import VERSION
    assert await async_setup_component(hass, "http", {}); hass.config.components.add("frontend"); hass.data[DATA_EXTRA_MODULE_URL] = set()
    j = MockConfigEntry(domain=DOMAIN, title="Jan Testowy", data={"kind":"donor"}, options={"sex":MALE,"events":[]}); j.add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {}); await hass.async_block_till_done()
    assert hass.data[DATA_EXTRA_MODULE_URL] == {f"/krwiodawca/raport-card.js?v={VERSION}"}
    web = await hass_client_no_auth(); r = await web.get("/krwiodawca/raport-card.js"); body = await r.text()
    assert r.status == 200 and "javascript" in r.headers["Content-Type"] and "krwiodawca-raport-card" in body and "Jan Testowy" not in body
    assert "innerHTML" not in body and "eval(" not in body
    for path in ("/krwiodawca/../__init__.py", "/krwiodawca/%2e%2e/const.py", "/krwiodawca/const.py", f"/api/krwiodawca/{j.entry_id}/donacje.pdf", f"/api/krwiodawca/{j.entry_id}/donacje.csv?authSig=zly"):
        assert (await web.get(path)).status in (401, 403, 404), path
    assert await hass.config_entries.async_unload(j.entry_id)

async def test_plan_button(hass, aioclient_mock, freezer):
    """Zaplanuj działa z akcją z listy i z samą datą, a bez nich mówi, czego brakuje."""
    await hass.config.async_set_time_zone("Europe/Warsaw"); freezer.move_to("2027-01-02 09:00:00+00:00"); mock(aioclient_mock)
    r = MockConfigEntry(domain=DOMAIN, title="O", data={"kind":"region"}, options={"home":{"latitude":51.10,"longitude":22.5},"distance":40,"events":[]}); r.add_to_hass(hass)
    j = MockConfigEntry(domain=DOMAIN, title="Jan", data={"kind":"donor"}, options={"sex":MALE,"events":[]}); j.add_to_hass(hass)
    with patch("custom_components.krwiodawca.coordinator.GEOCODE_PAUSE", 0):
        assert await hass.config_entries.async_setup(r.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
    if j.state.value == "not_loaded": assert await hass.config_entries.async_setup(j.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True); dd = j.runtime_data; E = lambda p, k: f"{p}.krwiodawca_jan_{k}"; st = lambda p, k: hass.states.get(E(p, k))
    async def call(d_, s_, k, **x): await hass.services.async_call(d_, s_, {"entity_id":E(d_, k), **x}, blocking=True); await hass.async_block_till_done()
    with pytest.raises(Exception, match="Wybierz akcję z listy albo ustaw datę"): await call("button","press","plan")
    # sama data
    await call("select","select_option","form_type",option=PLASMA); await call("date","set_value","form_date",date="2027-01-20"); await call("button","press","plan")
    assert st("sensor","planned").state == "2027-01-20" and dd.planned.kind == PLASMA and dd.planned.place == "" and st("date","form_date").state == "2027-01-02"
    with pytest.raises(Exception, match="Wybierz akcję"): await call("button","press","plan")  # drugie naciśnięcie nie tworzy niczego nowego
    assert st("sensor","planned").state == "2027-01-20" and len(dd.donations) == 1
    # akcja z listy ustawia datę i rodzaj
    opt = st("select","drive").attributes["options"][0]; await call("select","select_option","drive",option=opt); day = st("date","form_date").state
    assert st("select","drive").state == opt and st("select","form_type").state == WHOLE and f"{day[8:]}.{day[5:7]}" == opt[:5]
    await call("button","press","plan"); assert st("sensor","planned").state == day and dd.planned.place and len(dd.donations) == 1 and st("select","drive").state == "unknown"
    # zmiana daty rezygnuje z akcji; akcja, która zniknęła, nie tworzy planu
    await call("select","select_option","drive",option=opt); await call("date","set_value","form_date",date="2027-03-03"); assert st("select","drive").state == "unknown"
    await call("select","select_option","drive",option=opt)
    with patch.object(type(dd), "drive_choices", return_value={}), pytest.raises(Exception, match="nie ma już na liście"): await call("button","press","plan")
    await call("button","press","cancel_plan"); assert st("sensor","planned").state == "unknown" and not dd.donations
    # ostrzeżenia znikają po poprawce
    notes = lambda: [k.rpartition("_")[2] for k in hass.data.get("persistent_notification", {})]
    await dd.async_put(D(d(2027,1,20),PLASMA,600)); w = D(d(2027,1,2),WHOLE,450); await dd.async_put(w); assert notes() == ["plan"]
    await dd.async_remove(w.id); assert notes() == []
    a, b = D(d(2026,12,1),PLASMA,600), D(d(2026,12,5),PLASMA,600); await dd.async_put(a); await dd.async_put(b); assert notes() == ["gap"]
    b.day = d(2026,12,15); await dd.async_put(b); assert notes() == []
    for e in (j, r): assert await hass.config_entries.async_unload(e.entry_id)

async def test_random_clicks(hass, aioclient_mock, freezer):
    """Losowe używanie wszystkich encji dawcy: dane pozostają spójne, a jedyne błędy to czytelne komunikaty."""
    import random
    from homeassistant.exceptions import ServiceValidationError
    await hass.config.async_set_time_zone("Europe/Warsaw"); mock(aioclient_mock); rnd = random.Random(int(__import__("os").environ.get("SEED", 5)))
    for sex in (MALE, FEMALE):
        freezer.move_to("2027-01-02 09:00:00+00:00"); j = MockConfigEntry(domain=DOMAIN, title=f"Jan {sex}", data={"kind":"donor"}, options={"sex":sex,"events":[],"in_ha":True,"period_info":True}); j.add_to_hass(hass)
        assert await hass.config_entries.async_setup(j.entry_id); await hass.async_block_till_done(wait_background_tasks=True)
        for step in range(250):
            dd = j.runtime_data; today = dt_util.now().date(); n = f"jan_{sex}"
            act = rnd.choice(["save","plan","confirm","cancel_plan","date","date","kind","amount","doses","remove","time","reload","calendar"])
            try:
                if act in ("save","plan","confirm","cancel_plan"): await hass.services.async_call("button","press",{"entity_id":f"button.krwiodawca_{n}_{act}"},blocking=True)
                elif act == "date": await hass.services.async_call("date","set_value",{"entity_id":f"date.krwiodawca_{n}_form_date","date":(today + timedelta(rnd.randint(-400, 120))).isoformat()},blocking=True)
                elif act == "kind": await hass.services.async_call("select","select_option",{"entity_id":f"select.krwiodawca_{n}_form_type","option":rnd.choice(KINDS)},blocking=True)
                elif act == "amount": await hass.services.async_call("number","set_value",{"entity_id":f"number.krwiodawca_{n}_amount_{rnd.choice([WHOLE, PLASMA, PLATELETS, 'extra_plasma'])}","value":rnd.randint(1, 1000)},blocking=True)
                elif act == "doses": await hass.services.async_call("number","set_value",{"entity_id":f"number.krwiodawca_{n}_platelet_doses","value":rnd.randint(1, 30) / 10},blocking=True)
                elif act == "remove" and dd.donations: await hass.services.async_call(DOMAIN,"remove_donation",{"config_entry_id":j.entry_id,"donation_id":rnd.choice(dd.donations).id},blocking=True)
                elif act == "time": freezer.tick(86400 * rnd.randint(1, 9)); async_fire_time_changed(hass)
                elif act == "reload": assert await hass.config_entries.async_reload(j.entry_id)
                elif act == "calendar": await hass.services.async_call("calendar","get_events",{"entity_id":f"calendar.krwiodawca_{n}_donations","start_date_time":"2025-01-01 00:00:00","end_date_time":"2030-01-01 00:00:00"},blocking=True,return_response=True)
            except ServiceValidationError as err: assert str(err), act
            await hass.async_block_till_done(); dd = j.runtime_data; today = dt_util.now().date(); S = lambda k: hass.states.get(f"sensor.krwiodawca_{n}_{k}")
            plans = [x for x in dd.donations if x.planned]; past = [x for x in dd.donations if not x.planned]
            assert len(plans) <= 1 and len({x.id for x in dd.donations}) == len(dd.donations) and all(x.day <= today for x in past), (step, act)
            assert float(S("total").state) == round(sum(x.total for x in past) / 1000, 3) and S("planned").state == (plans[0].day.isoformat() if plans else "unknown"), (step, act)
            assert not [s for s in hass.states.async_all() if n in s.entity_id and s.state == "unavailable" and not s.entity_id.startswith("button.")], (step, act)
            EX.report("Jan", sex, None, 0, list(dd.donations), dt_util.now()) if step % 25 == 0 else None
            assert len(EX.from_csv(EX.to_csv(dd.donations, today), today)) == len(past), (step, act)
        assert await hass.config_entries.async_unload(j.entry_id)

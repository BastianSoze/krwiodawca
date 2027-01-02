"""Stałe integracji Krwiodawca."""

from __future__ import annotations

DOMAIN = "krwiodawca"
VERSION = "1.1.1"
USER_AGENT = f"HomeAssistant-Krwiodawca/{VERSION}"

URL_STOCK = "https://krew.info/zapasy/"
URL_DRIVES = "https://krwiodawcy.org/akcje-wyjazdowe/"
URL_LUBLIN_YEAR = "https://www.rckik.lublin.pl/harmonogram-roczny-akcji.html"
URL_LUBLIN_NOW = "https://www.rckik.lublin.pl/terenowe-akcje-poboru-krwi/"
URL_GEOCODE = "https://nominatim.openstreetmap.org/search"

CONF_KIND = "kind"
KIND_REGION = "region"
KIND_DONOR = "donor"
KIND_MAIL = "mail"

# Zapasy i akcje: użytkownik podaje tylko miejsce i odległość
CONF_HOME = "home"
CONF_TOWN = "town"
CONF_PLACE = "place"
CONF_STATION = "station"
CONF_LINKS = "links"
NO_STATION = "none"
CONF_DISTANCE = "distance"
CONF_EXTRA = "extra"
CONF_EXTRA_VOIV = "extra_voivodeships"
CONF_EXTRA_TOWNS = "extra_towns"
CONF_GROUPS = "groups"
CONF_THRESHOLD = "threshold"
CONF_DRIVE_CLOSED = "drive_closed"
CONF_NOTIFY = "notify"
CONF_EVENTS = "events"
CONF_EMAIL = "email"  # adresy, na które idą powiadomienia i raport
CONF_IN_HA = "in_ha"
CONF_TIME = "time"
CONF_DAYS = "days"
REGION_EVENTS = ["shortage", "shortage_end", "new_drive", "drive_soon", "centre_message", "station_change"]
REGION_EVENTS_DEFAULT = ["shortage", "drive_soon", "station_change"]
BACKUP_DIR = "krwiodawca_kopie"
CONF_RESTORE = "restore"
SIGNAL_DRIVES = f"{DOMAIN}_drives"
DONOR_EVENTS = ["whole_ready", "plasma_ready", "platelets_ready", "plan_tomorrow", "badge_reached", "tax_time", "fuel_change", "praise", "loyalty_new", "unlocked"]
DONOR_EVENTS_DEFAULT = ["whole_ready", "plan_tomorrow", "badge_reached", "tax_time", "fuel_change", "praise", "loyalty_new", "unlocked"]
DEFAULT_TIME = "09:00:00"
DEFAULT_DAYS = 2
DEFAULT_DISTANCE = 40
NEAREST_CENTRES = 3

# Dawca
CONF_SEX = "sex"
CONF_GROUP = "blood_group"
CONF_PERIOD = "period_info"
CONF_PERIOD_ENTITY = "period_entity"
CONF_EARLIER = "earlier_litres"
CONF_LEAVE = "leave"
CONF_TAX = "tax"
CONF_LOYALTY = "loyalty"
CONF_LOYALTY_MODE = "loyalty_mode"
CONF_INVITED = "invited"
CONF_LOYALTY_START = "loyalty_start"
CONF_LOYALTY_USED = "loyalty_used"

FEMALE = "female"
MALE = "male"

GROUPS = ["0-", "0+", "A-", "A+", "B-", "B+", "AB-", "AB+"]

WHOLE = "whole"
PLASMA = "plasma"
PLATELETS = "platelets"
COMBO = "platelets_plasma"
TYPES = [WHOLE, PLASMA, PLATELETS]  # składniki
KINDS = [*TYPES, COMBO]  # rodzaje zabiegów
TYPE_PL = {WHOLE: "krew pełna", PLASMA: "osocze", PLATELETS: "płytki krwi", COMBO: "płytki i osocze"}
DEFAULT_ML = {WHOLE: 450, PLASMA: 600, PLATELETS: 250}
DEFAULT_EXTRA_PLASMA = 200

# Poziomy zapasów od najniższego
CRITICAL = "critical"
LOW = "low"
MEDIUM = "medium"
SUFFICIENT = "sufficient"
HIGH = "high"
STOPPED = "stopped"
PLASMA_ONLY = "plasma_only"
UNKNOWN = "no_data"
LEVELS = [CRITICAL, LOW, MEDIUM, SUFFICIENT, HIGH]
ALL_LEVELS = [*LEVELS, STOPPED, PLASMA_ONLY, UNKNOWN]
LEVEL_PL = {
    CRITICAL: "bardzo niski",
    LOW: "niski",
    MEDIUM: "średni",
    SUFFICIENT: "wystarczający",
    HIGH: "wysoki",
    STOPPED: "pobór wstrzymany",
    PLASMA_ONLY: "tylko osocze",
    UNKNOWN: "brak danych",
}

# centrum -> (województwo, szerokość, długość, strona)
CENTRES: dict[str, tuple[str, float, float, str]] = {
    "Białystok": ("podlaskie", 53.1333, 23.1643, "https://rckik.bialystok.pl/"),
    "Bydgoszcz": ("kujawsko-pomorskie", 53.1235, 18.0076, "https://rckik-bydgoszcz.com.pl/"),
    "Gdańsk": ("pomorskie", 54.3523, 18.6491, "https://krew.gda.pl/"),
    "Kalisz": ("wielkopolskie", 51.7611, 18.0910, "https://krwiodawstwo.kalisz.pl/"),
    "Katowice": ("śląskie", 50.2584, 19.0275, "https://rckik-katowice.pl/"),
    "Kielce": ("świętokrzyskie", 50.8703, 20.6275, "https://rckik-kielce.com.pl/"),
    "Kraków": ("małopolskie", 50.0614, 19.9366, "https://rckik.krakow.pl/"),
    "Lublin": ("lubelskie", 51.2506, 22.5701, "https://rckik.lublin.pl/"),
    "Łódź": ("łódzkie", 51.7706, 19.4739, "https://krwiodawstwo.pl/"),
    "Olsztyn": ("warmińsko-mazurskie", 53.7799, 20.4942, "https://rckikol.pl/"),
    "Opole": ("opolskie", 50.6721, 17.9253, "https://rckik-opole.com.pl/"),
    "Poznań": ("wielkopolskie", 52.4069, 16.9299, "https://rckik.poznan.pl/"),
    "Racibórz": ("śląskie", 50.0919, 18.2193, "https://rckik.pl/"),
    "Radom": ("mazowieckie", 51.4025, 21.1471, "https://rckik.radom.pl/"),
    "Rzeszów": ("podkarpackie", 50.0413, 21.9990, "https://rckk.rzeszow.pl/"),
    "Słupsk": ("pomorskie", 54.4641, 17.0287, "https://krwiodawstwo.slupsk.pl/"),
    "Szczecin": ("zachodniopomorskie", 53.4289, 14.5530, "https://www.krwiodawstwo.szczecin.pl/"),
    "Wałbrzych": ("dolnośląskie", 50.7714, 16.2843, "https://rckik.walbrzych.pl/"),
    "Warszawa": ("mazowieckie", 52.2298, 21.0118, "https://rckik-warszawa.com.pl/"),
    "Wrocław": ("dolnośląskie", 51.1000, 17.0333, "https://rckik.wroclaw.pl/"),
    "Zielona Góra": ("lubuskie", 51.9355, 15.5064, "https://rckik.zgora.pl/"),
    "Centrum MSWiA": ("mazowieckie", 52.2298, 21.0118, "https://ckikmswia.pl/"),
}
VOIVODESHIPS = sorted({c[0] for c in CENTRES.values()})

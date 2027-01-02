<p align="center">
  <img src="custom_components/krwiodawca/brand/logo.png" alt="Krwiodawca" width="420">
</p>

<p align="center">
  Dodatek do Home Assistant dla honorowych dawców krwi w Polsce.
</p>

---

Krwiodawca pilnuje terminów kolejnych donacji, liczy litry, odznaki i ulgę podatkową, a do tego śledzi zapasy krwi, akcje poboru i komunikaty Twojej stacji krwiodawstwa. Nie wymaga konta, klucza ani innych integracji.

> [!NOTE]
> To projekt prywatny i nieoficjalny. Nie jest powiązany z Narodowym Centrum Krwi, centrami krwiodawstwa ani PCK. O dopuszczeniu do oddania krwi zawsze decyduje lekarz.

## Co potrafi

**Donacje**
- krew pełna, osocze, płytki oraz płytki razem z osoczem, z edycją ilości
- najbliższy możliwy termin dla każdego składnika, z limitami w 12 miesiącach osobno dla kobiet i mężczyzn
- suma oddanej krwi, odznaki, legitymacje i postęp do następnego progu
- humorystyczna pochwała za każdą donację i odznakę
- kwota ulgi w PIT oraz informacja o zwolnieniu z pracy
- kropelki z programu „Każda kropla jest cenna”, gdy ruszy nowa edycja
- zniżki i uprawnienia, które pojawiają się po osiągnięciu progu

**Okolica**
- zapasy krwi w Twoim województwie i alerty o brakach
- akcje poboru w wybranej odległości od domu, także w kalendarzu
- wybrana stacja: adres, godziny, telefon, profile w sieci i komunikaty o zmianach, awariach i dniach nieczynnych
- planowanie donacji na wybranej akcji albo w dowolnym dniu

**Wygoda**
- każde powiadomienie włączasz osobno: w Home Assistant, na telefonie, e-mailem albo przez własny skrypt
- przypomnienie 3 dni przed terminem i raz tydzień po nim, jeśli donacji jeszcze nie było
- raport PDF i kopia CSV: otwórz, udostępnij, wyślij e-mailem albo zapisz prosto z karty na pulpicie
- blokada planowania w czasie przerwy po donacji, a przerwy widać w kalendarzu
- eksport i import CSV, automatyczna kopia przed usunięciem dawcy
- kilku dawców w jednym domu
- dla kobiet: opcjonalne przypomnienie o zasadach w czasie okresu, z czujnikiem cyklu albo bez niego
- interfejs po polsku i angielsku

## Instalacja

Potrzebujesz Home Assistant 2026.12 lub nowszego.

**1. Zainstaluj dodatek.** Kliknij przycisk, a otworzy się Marketplace w Twoim Home Assistant:

[![Otwórz w Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=BastianSoze&repository=krwiodawca&category=integration)

**2. Dodaj integrację:**

[![Dodaj integrację](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=krwiodawca)

<details>
<summary>Przycisk nie działa? Zrób to ręcznie</summary>

**Przez Marketplace:** wejdź w **Ustawienia → Marketplace → Dodaj z linku** i wpisz `BastianSoze/krwiodawca`.

**Bez Marketplace:**

1. Pobierz to repozytorium (**Code → Download ZIP**) i rozpakuj je.
2. Skopiuj folder `custom_components/krwiodawca` do `/config/custom_components/`.
3. Uruchom ponownie Home Assistant.

Potem wejdź w **Ustawienia → Urządzenia oraz usługi → Dodaj integrację** i wybierz **Krwiodawca**.

</details>

## Konfiguracja

Są trzy rodzaje wpisów. Dodaj te, których potrzebujesz, w dowolnej kolejności:

| Wpis | Co podajesz |
|---|---|
| **Zapasy krwi i akcje w okolicy** | Miejscowość i odległość. Gmina, powiat, województwo i najbliższe centra ustawią się same, a stację wybierzesz z listy. |
| **Dawca krwi** | Imię i płeć, opcjonalnie grupę krwi i litry oddane wcześniej. Dodaj osobny wpis dla każdej osoby. |
| **Konto e-mail** | Nieobowiązkowo: adres i hasło skrzynki, z której mają wychodzić raporty i powiadomienia. |

Powiadomienia, historię, import i eksport znajdziesz w opcjach wpisu.

### E-mail

1. Dodaj wpis **Konto e-mail**. Dla Gmaila, WP, o2, Onetu i Interii serwer ustawi się sam, a na skrzynkę przyjdzie wiadomość próbna.
2. W opcjach dawcy lub okolicy otwórz **Powiadomienia** i wpisz adresy odbiorców.
3. Raport PDF z kopią CSV wysyła przycisk **Wyślij raport e-mailem**.

Gmail i Onet wymagają osobnego hasła do aplikacji. W WP, o2 i Interii trzeba czasem włączyć SMTP w ustawieniach poczty.

## Karta raportu

W edytorze pulpitu wybierz **Dodaj kartę → Raport krwiodawcy**. Karta instaluje się razem z dodatkiem. Jeśli jej nie widać, odśwież stronę albo uruchom ponownie aplikację.

```yaml
type: custom:krwiodawca-raport-card
entity: sensor.krwiodawca_jan_total  # dowolna encja dawcy; bez niej karta użyje pierwszego
```

## Przykładowa karta

Encje dawcy mają w nazwie jego imię. Dla Jana będzie to na przykład:

```yaml
type: entities
title: Krwiodawstwo
entities:
  - sensor.krwiodawca_jan_next_whole
  - sensor.krwiodawca_jan_total
  - sensor.krwiodawca_jan_badge
  - sensor.krwiodawca_station
  - sensor.krwiodawca_next_drive
  - select.krwiodawca_jan_form_type
  - date.krwiodawca_jan_form_date
  - number.krwiodawca_jan_amount_whole
  - button.krwiodawca_jan_save
```

Są też akcje `krwiodawca.add_donation` i `krwiodawca.remove_donation` do własnych automatyzacji.

## Skąd są dane

| Dane | Źródło |
|---|---|
| Zapasy krwi | krew.info |
| Akcje poboru, lista stacji, zniżki na paliwo | krwiodawcy.org |
| Akcje w lubelskim | RCKiK Lublin |
| Komunikaty | strona wybranego centrum |
| Kropelki | strona wybranego centrum, twojakrew.pl, Narodowe Centrum Krwi, krwiodawcy.org, RCKiK Kalisz |
| Wyszukiwanie miejscowości | © autorzy OpenStreetMap (Nominatim) |
| Wbudowana lista miejscowości | GeoNames, CC BY 4.0 |

Dodatek czyta publiczne strony, więc gdy któraś zmieni układ albo przestanie działać, ta jedna część może się nie odświeżać. Terminy, statystyki, przypomnienia i raport działają bez internetu.

Zasady i przerwy między donacjami opierają się na rozporządzeniu Dz.U. 2025 poz. 756. Lista zniżek innych niż paliwowe ma stan na 1 stycznia 2027 r.

## Prywatność

Historia donacji zostaje w Twoim Home Assistant. Opuszcza go tylko wtedy, gdy wyślesz raport lub włączysz powiadomienia e-mailem albo na telefon. Hasło do poczty też jest zapisane tylko w Twoim Home Assistant. Poza tym na zewnątrz trafiają tylko nazwy miejscowości, do wyszukiwarki OpenStreetMap.

## Błędy i pomysły

Zgłoś je w zakładce **[Issues](https://github.com/BastianSoze/krwiodawca/issues)**. Podaj wersję dodatku i wpis z dziennika. Nie wklejaj danych osobowych ani historii donacji.

## Licencja

Kod jest na licencji [MIT](LICENSE). Czcionki DejaVu w folderze `fonts` mają [własną licencję](custom_components/krwiodawca/fonts/LICENSE.txt).

Dodatek powstał z pomocą Claude.

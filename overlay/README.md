# Sorsa Overlay

Aiemmin nimellä iRacing Overlays. Vanhat asetukset (%APPDATA%\IRacingOverlays\settings.json) siirtyvät automaattisesti ensimmäisellä käynnistyksellä.

Kevyt Windows-sovellus (C# / WPF / .NET 8), joka piirtää iRacingin päälle kaksi overlayta:

- **Standings**: oman luokan sijoitukset, auton numero, kuljettaja ja tiimi (tiimisessioissa), ero kärkeen ja intervalli (0,1 s), trendinuoli, nopein ja edellinen kierros, viiden puhtaan kierroksen keskiarvo, stintin kierros (OUT/PIT), varikkokäynnit, edellinen stintti (kierrokset + minuutit) ja kisan arvioitu kierrosmäärä.
- **Weather**: ilman ja radan lämpötila (trendi ja 30 minuutin käyrä), tuuli suhteessa autoon (km/h), kosteus ja kastepiste, pilvisyys, sumu, sade, radan märkyys (iRacingin termein) ja kellonaika.

- **Relative**: radalla lähimmät autot edessä ja takana (oletuksena 5 + 5). Rivillä näkyvät sija luokassa, auton numero, kuljettaja ja tiimi, rengas (D/W), lisenssi, stintin kierros (OUT, PIT tai L3 = kolmas aikakierros) ja ero iRacingin tapaan. Saman luokan autoille näkyy 1–3 nuolta: ▲ vihreä = saavutat, ▼ punainen = häviät.

Sovellus ei käytä ulkoisia kirjastoja: se lukee iRacingin jaettua muistia suoraan.

## Kääntäminen

Tarvitset **.NET 8 SDK:n** (https://dotnet.microsoft.com/download/dotnet/8.0) tai **Visual Studio 2022 Community** -version, jossa on ".NET desktop development" -työkuorma.

**Komentoriviltä:** aja `build.bat`. Valmis ohjelma on tiedostossa `publish\SorsaOverlay.exe` (yksi tiedosto, noin 1 Mt).

**Visual Studiossa:** avaa `SorsaOverlay.csproj` ja paina F5.

Ohjelman ajamiseen riittää **.NET 8 Desktop Runtime**. SDK sisältää sen valmiiksi.

## Käyttö

1. Aseta iRacingin näyttötilaksi **Borderless** tai **Windowed**. Exclusive fullscreenissä overlayt eivät näy.
2. Käynnistä `SorsaOverlay.exe`. Ikoni ilmestyy ilmoitusalueelle (tray).
3. Overlayt näkyvät, kun istut autossa. Asetuksella `ShowWhenNotInCar` ne näkyvät myös katsellessa.

| Pikanäppäin | Toiminto |
|---|---|
| `Ctrl+Shift+L` | Muokkaustila päälle/pois: raahaa hiirellä, skaalaa rullalla. Sijainti tallentuu, kun muokkaustila suljetaan. |
| `Ctrl+Shift+R` | Rivitila: Kaikki → Kärki + lähimmät → Vain lähimmät |
| `Ctrl+Shift+H` | Piilota/näytä overlayt |

Samat toiminnot löytyvät tray-ikonin valikosta. Muokkaustilan saa päälle myös tuplaklikkaamalla ikonia.

## Asetukset

Asetustiedosto on `%APPDATA%\SorsaOverlay\settings.json`. Avaa se tray-valikon kohdasta "Open settings file" ja ota muutokset käyttöön kohdasta "Reload settings".

Tärkeimmät asetukset:

- `Standings.RowMode` (`All` / `LeaderAndNearby` / `Nearby`) ja `NearbyCount`: montako autoa näytetään edessä ja takana.
- `Standings.Columns`: yksittäisten sarakkeiden piilotus. `Team` näkyy vain tiimisessioissa. `License` (lisenssi + iRating iRacingin tapaan) on oletuksena pois.
- `*.BackgroundOpacity`, `*.Scale`, `*.Enabled`
- `Weather.TemperatureUnit` (`C`/`F`) ja `Weather.WindUnit` (`m/s` / `km/h`)
- `Behavior.CleanLapFactor` (1.07): Avg5:een kelpaa enintään 107 % parhaasta kierroksesta.
- `Behavior.TrendLaps` (3) ja `TrendThresholdSeconds` (0.1): trendinuolen herkkyys.
- `Estimate.*`: kierrosarvion oletusarvot ja sarja-/ratakohtaiset profiilit (ks. alla).
- `Hotkeys.*`: pikanäppäimet, esim. `"Ctrl+Alt+F9"`.

### Kierrosarvion profiilit

Ennen kuin ensimmäiset stintit ja varikkokäynnit on mitattu, arvio käyttää näitä oletusarvoja. Profiili valitaan radan nimen ja luokan perusteella. Molemmissa riittää, että annettu teksti sisältyy nimeen, ja tyhjä kenttä täsmää kaikkiin.

```json
"Estimate": {
  "DefaultStintLaps": 0,
  "DefaultPitLossSeconds": 60,
  "DefaultMinPitStops": 0,
  "Profiles": [
    { "Track": "Spa", "CarClass": "Clio", "StintLaps": 32, "PitLossSeconds": 58, "MinPitStops": 2 }
  ]
}
```

`StintLaps: 0` tarkoittaa, että arvio olettaa nolla varikkokäyntiä, kunnes oikeita stinttejä on mitattu. Jos `MinPitStops` on asetettu, Pits-sarake näyttää muodon `1/2`.

## Relative

- **Ero** lasketaan perässä tulevan auton todellisella vauhdilla: se kertoo, kuinka kauan siltä kului radan sama pätkä edellisellä kierroksella. Edellä olevalle autolle ero on plus-merkkinen ja takana olevalle miinusmerkkinen. Laskenta toimii myös silloin, kun olet paikallaan varikolla. Jos historiaa ei vielä ole, käytetään iRacingin arviota skaalattuna auton vauhtiin. Asetuksella `Relative.GapSource: "Estimated"` saa käyttöön pelkän iRacingin arvion (`CarIdxEstTime`).
- **Korkeus pysyy vakiona**, ja oma rivisi pysyy aina samalla paikalla: rivit varataan `CarsAhead + 1 + CarsBehind` -määrälle, ja tyhjät paikat jäävät tyhjiksi.
- **Nuolet** (saman luokan autot) näyttävät, kumpi oli nopeampi viimeisimmällä sektorilla, jonka molemmat ovat ajaneet. Kun perässä ajava auto ylittää sektorirajan, verrataan molempien aikoja juuri sillä sektorilla. Sektorirajat tulevat iRacingista. Yksi nuoli = ero vähintään 0,1 s, kaksi = 0,3 s, kolme = 0,5 s (`Relative.TrendLevels`). Taso laskee vasta, kun ero on 0,04 s kynnyksen alapuolella (`TrendHysteresis`). Asetuksella `Relative.TrendMode: "Lap"` nuolet vertaavat sen sijaan eron muutosta koko kierroksella. Nuolet nollautuvat varikkokäynnissä.
- **Värit** kuten iRacingissa: punainen nimi = auto, joka on kierroksella edellä (kierrostaa sinua), sininen = auto, jonka sinä kierrostat, harmaa = varikolla. Monen luokan sessioissa sija ja reunapalkki ovat luokan värisiä.
- **Rengas**: D = kuiva, W = märkä. Jos autolla on useita kuivia seoksia, näkyy S/M/H.
- **Varikolla seisovat autot piilotetaan ajon aikana:** kun olet itse radalla, autoja, jotka ovat olleet varikkotiellä yli 60 s, ei näytetä (`Relative.HideParkedAfterSeconds`, 0 = näytä aina). Kun olet itse varikolla, kaikki autot näkyvät.
- Asetukset: `Relative.CarsAhead`, `CarsBehind` ja `Columns` (Team, Tire, License, Stint).

## Sarakkeet ja laskenta

- **Radalla olemattomat autot** (tallissa, yhteys katkennut, hinauksessa) näkyvät harmaina iRacingin virallisella sijallaan ilman eroja, eikä niitä käytetä muiden erojen laskemiseen.
- **Gap / Int**: lasketaan sovelluksen omista ajanottopisteistä (100 pistettä per kierros) eikä iRacingin F2Time-arvosta, joten luvut eivät välky. "+1L" tarkoittaa, että auto on kierroksen tai enemmän perässä.
- **Trendinuoli**: vertaa intervallia samaan edellä ajavaan autoon `TrendLaps` kierrosta sitten. ▲ vihreä = auto saavuttaa edellä ajavaa, ▼ punainen = auto jää edellä ajavasta. Sama merkintätapa kuin Relativessa.
- **Best / Last**: violetti = luokan nopein, vihreä = kuljettajan oma ennätys, harmaa = in- tai outlap.
- **Avg5**: viiden viimeisimmän puhtaan kierroksen keskiarvo. Pois jätetään in- ja outlapit, kisan ensimmäinen kierros, full course yellow -kierrokset sekä kierrokset, jotka ovat yli 107 % parhaasta. Arvo näytetään, kun puhtaita kierroksia on vähintään 3.
- **Stint**: monesko aikakierros stintissä on menossa (outlap = OUT, varikkotiellä = PIT, sen jälkeen 1, 2, 3…). Jos liityt kesken kisan, näkyy "–", kunnes auto on käynyt varikolla.
- **Pits**: pysähdykset varikkopaikalla. Drive-through ei kasva lukua. Hinaus varikolle lasketaan pysähdykseksi.
- **Pit lane**: edellisen varikkokäynnin aika varikkotielle tulosta sieltä poistumiseen (`Columns.PitLane`). Aika näkyy vain, jos ohjelma oli käynnissä auton ajaessa varikkotielle.
- **Prev stint**: edellisen stintin pituus. Kierroksiin lasketaan sekä in- että outlap.
- **Kierrosarvio** (otsikossa, esim. `Lap 48 / ~91–92`): perustuu kokonaiskärjen ja oman luokan kärjen Avg5-vauhtiin, jäljellä olevaan aikaan, jäljellä oleviin varikkokäynteihin (mitattu stintin pituus) ja mitattuun varikkokäynnin aikahäviöön, joka lasketaan näin: inlap + outlap − 2 × Avg5. Haarukka tulee ±0,3–0,5 %:n vauhtivaihtelusta. Kierrosrajoitteisessa kisassa luku on tarkka.

## Tuulen kalibrointi

iRacingin dokumentaatio ei kerro tuulen suunnan ja auton suunnan merkkikäytäntöjä yksiselitteisesti. Tarkista siksi ensimmäisellä ajokerralla, että suunta on oikein:

- Jos nuoli osoittaa täsmälleen väärään suuntaan (vasta- ja myötätuuli ovat vaihtaneet paikkaa), aseta `"WindDirectionOffsetDeg": 180`.
- Jos vasen ja oikea menevät peilikuvana, aseta `"InvertYaw": true`.

Diagnostiikkatiedoston kohta "Wind calibration" näyttää auton suunnan, tuulen suunnan ja sen, millä puolella autoa auringon pitäisi laskennan mukaan olla. Jos aurinko on ajaessa todellisuudessa eri puolella, suuntakäytäntö on väärin.

## Vianetsintä

- Lokitiedosto on `%APPDATA%\SorsaOverlay\log.txt`.
- **Save diagnostics** (tray-valikko) tallentaa saman kansion tiedostoon autojen tilan, kaikki SDK-muuttujat yksiköineen ja session tiedot. Lähetä tämä tiedosto, jos jokin luku näyttää väärältä.

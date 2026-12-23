# OpenDartboard Companion

Service compagnon pour [OpenDartboard](https://github.com/OpenDartboard/OpenDartboard), à poser dans
`companion/` de votre fork. Il tourne sur le même Raspberry Pi Zero 2 W que `opendartboard` et ajoute :

- **des jeux** : 301 / 501 (double out optionnel), Cricket, Tour de l'horloge ;
- **la ring light WLED pilotée par le jeu** : effet par événement (triple, double, bull, 180, bust,
  victoire, joueur suivant à sa couleur…), réglable par jeu ;
- **une interface joueur web** : on scanne le QR code collé à côté de la cible, la partie s'ouvre dans
  le navigateur du téléphone, les scores arrivent tout seuls depuis la détection.

Le cœur C++ n'est pas modifié : le compagnon lit le flux officiel `ws://127.0.0.1:13520/scores`.
Python 3 standard uniquement, aucune dépendance pip (`qrencode` en option pour le QR code).

```
 3 caméras ──► opendartboard (C++) ──ws :13520/scores──► companion (Python)
                                                             │  ├─ moteur de jeux + annuler/corriger
                                                             │  ├─ HTTP JSON ──► WLED (ESP32) ─► ring light
                                                             │  └─ HTTP + ws :8080/ws
                                                             ▼
                                         téléphones des joueurs (QR code) / écran TV
```

## Installation sur le Pi

```bash
# depuis votre PC
scp -r companion pi@opendartboard.local:~
ssh pi@opendartboard.local
cd ~/companion && ./deploy/install.sh
sudo nano /etc/opendartboard-companion/config.json   # nom de la cible, IP du WLED
sudo systemctl restart opendartboard-companion
journalctl -u opendartboard-companion -f             # logs
```

Puis ouvrez `http://<ip-du-pi>:8080/print.html` et imprimez le QR code de la cible.
Pour une URL sans port, mettez `"http_port": 80`.

## Le réseau dans un bar

Le téléphone doit pouvoir joindre le Pi. Deux montages :

| | A. Wi-Fi du bar | B. Le Pi crée son propre Wi-Fi |
|---|---|---|
| Principe | Pi, WLED et téléphones sur le même Wi-Fi | Hotspot sur le Pi, le WLED et les joueurs s'y connectent |
| QR codes | 1 : l'URL du jeu | 2 : rejoindre le Wi-Fi, puis l'URL (voir `wifi_qr`) |
| À vérifier | **L'isolation des clients doit être désactivée.** Les Wi-Fi invités l'activent souvent, et le téléphone ne voit alors plus le Pi. Réservez aussi une IP fixe (bail DHCP) au Pi, sinon le QR code imprimé devient faux. | Le téléphone n'a plus Internet sur ce Wi-Fi (Android peut le signaler). Une seule radio sur le Pi Zero 2 W : il ne peut plus être sur le Wi-Fi du bar en même temps. |

Montage B (Raspberry Pi OS Bookworm, NetworkManager) :

```bash
sudo nmcli device wifi hotspot ifname wlan0 ssid OpenDartboard-Cible1 password "motdepasse"
sudo nmcli connection modify Hotspot connection.autoconnect yes
# le Pi devient 10.42.0.1 ; dans config.json : "public_url": "http://10.42.0.1:8080/"
# et "wifi_qr": {"ssid": "OpenDartboard-Cible1", "password": "motdepasse"}
```

Plusieurs cibles = un Pi par cible, chacun avec son `board_name` et son QR code.

## Déroulement d'une partie

1. Un joueur scanne le QR code, choisit le jeu, ajoute les prénoms, lance la partie.
2. Son téléphone reçoit un **code PIN** (en haut à droite). Les autres téléphones voient la partie en
   spectateur. Ils tapent le PIN pour pouvoir aussi corriger ou passer au joueur suivant.
3. Chaque fléchette détectée s'affiche. Après 3 fléchettes, un bust ou une victoire, les fléchettes
   suivantes sont ignorées jusqu'au retrait des fléchettes. Le message `END` de la détection, ou le
   bouton « Joueur suivant », passe au joueur suivant.
4. Toucher une fléchette du tour permet de la corriger. « Saisir » ajoute une fléchette ratée par la
   détection, « Annuler » retire la dernière action. Une fléchette détectée avec une confiance
   inférieure à 0,6 porte un « ? ».
5. Une cible inactive pendant `idle_release_min` minutes (15 par défaut) redevient libre pour d'autres
   joueurs. Une partie terminée est libre tout de suite.

## Ring light WLED

### ⚠️ La lumière sert aussi aux caméras

La ring light éclaire la cible pour la détection. Changer sa couleur ou sa luminosité change l'image
que voient les caméras. Le compagnon applique donc ces règles :

- Chaque effet est **court** (`duration_ms`), puis le compagnon remet **`detection_state`** (blanc fixe).
- Les effets longs (bust, 180, victoire) tombent au moment où les joueurs retirent leurs fléchettes.
- Sans partie en cours, `idle_state` lance une animation d'attente : personne ne lance à ce moment-là.
- **Calibrez OpenDartboard sous `detection_state`**, et vérifiez qu'un flash ne crée pas de fausse
  fléchette. Si c'est le cas, réduisez `duration_ms` ou désactivez l'événement (`null`).

Matériel conseillé : un ESP32 sous WLED et un ruban adressable RGBW (SK6812 RGBW en 5 V, ou WS2814 en
12/24 V) en blanc froid (~6000 K), proche de l'éclairage d'origine. Une simple barre LED blanche 12 V
ne se pilote pas par WLED.

### Configuration (`wled` dans config.json)

- `detection_state` : état WLED pendant le jeu. C'est un objet JSON `/json/state` complet, donc
  `{"ps": 1}` (un preset enregistré dans WLED) marche aussi.
- `events.<événement>` : `{"state": {...}, "duration_ms": 1500}`. `null` désactive l'événement.
  `"$player"` dans une couleur est remplacé par la couleur du joueur.
- `games.<x01|cricket|atc>.events` : surcharge par jeu. `games.<jeu>.detection_state` : lumière de base
  propre à un jeu.
- `priority` : quand une fléchette déclenche plusieurs événements (triple + 180 + victoire), seul le
  premier de la liste est joué.

| Événement | Quand |
|---|---|
| `game_start`, `next_player`, `game_won` | début, changement de joueur, victoire |
| `single`, `double`, `triple`, `bullseye`, `outer_bull`, `miss` | chaque fléchette |
| `ton` (100+), `score_180`, `bust`, `checkout` | X01 |
| `closed`, `points` | Cricket |
| `target_hit` | Tour de l'horloge |

Quelques numéros d'effets WLED : 0 Solid, 1 Blink, 2 Breathe, 3 Wipe, 9 Rainbow, 23 Strobe,
25 Strobe Mega, 28 Chase, 42 Fireworks, 89 Fireworks Starburst.

## API pour d'autres clients (TV, app native…)

- `GET /api/state` : état complet. `GET /api/info` : nom, URL, 20 derniers messages bruts du scorer.
  `GET /qr.svg[?wifi=1]`, `GET /health`.
- `ws://<pi>:8080/ws` : reçoit `{"type":"state"}`, `{"type":"event","events":[...]}` et
  `{"type":"control"}`. Envoie `hello`, `new_game {kind, players, options}`, `claim {pin}`,
  `next_player`, `undo`, `manual_dart {code}`, `edit_dart {index, code}`, `end_game`, avec `token` pour
  les actions de partie.

## Développer sans le matériel

```bash
python3 tools/mock_scorer.py --random 2      # faux OpenDartboard sur :13520 (ou tapez T20, D16, END…)
python3 tools/mock_wled.py 8099              # faux WLED qui affiche les commandes reçues
python3 -m odb_companion -c config.json -v   # avec "wled": {"host": "127.0.0.1", "port": 8099}
python3 -m unittest discover -s tests -t .   # tests
```

Pour ajouter un jeu : une sous-classe de `Game` dans `odb_companion/games.py` (`_apply`,
`_player_view`), une entrée dans `GAMES` et un bouton dans `web/index.html`.

## Limites connues

- Les codes `S1..T20`, `BULL`, `OUTER`, `MISS`, `END` suivent `docs/api.md`. Le sens exact de `END`
  (retrait des fléchettes) n'est pas encore vérifié sur le matériel. Mettez `"auto_next_on_end": false`
  pour ne passer au joueur suivant qu'avec le bouton.
- Le scoring d'OpenDartboard est encore « WIP » d'après sa feuille de route : la correction manuelle
  reste nécessaire.
- Sur `http://` en réseau local, Android ne permet pas l'installation en vraie PWA hors ligne (il faut
  HTTPS). « Ajouter à l'écran d'accueil » crée seulement un raccourci.
- Le projet amont demande d'ouvrir une issue avant toute pull request.

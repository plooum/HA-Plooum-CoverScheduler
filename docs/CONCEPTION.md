# Conception — Plooum Cover Scheduler

Document de travail, en français (conventions des dépôts Plooum : tout en français sauf le code et la documentation utilisateur). Décisions prises le 2026-12-16.

## Besoin

Ouvrir et fermer automatiquement des volets roulants selon l'heure, la pièce et la position du soleil. On fait des **groupes** de volets ; l'ouverture et la fermeture de chaque groupe se règlent à heure fixe ou selon le soleil (lever, coucher, nuit noire…).

Le moteur tourne côté serveur (une carte ne s'exécute que quand un tableau de bord est ouvert) : c'est cette intégration. La carte de réglage vivra dans HA-Plooum-Cards et ne parlera au moteur que par son API websocket, comme pour Plooum Climate Scheduler.

## Périmètre de la V1 (validé)

- Trois déclencheurs : heure fixe, lever / coucher ± décalage, hauteur du soleil (crépuscules civil −6°, nautique −12°, astronomique −18°, ou un angle libre).
- Bornes *pas avant* / *pas après* sur chaque événement.
- Position cible par événement.
- Événements en plus (0.3.0, décision du 2026-12-21) : autant d'ouvertures et de fermetures que l'on veut dans un plan (8 au plus), pour un volet entrouvert au crépuscule puis fermé à 23 h.
- Un plan semaine et un plan week-end optionnel.
- Reprise manuelle : le moteur n'agit qu'aux événements.
- Sécurité des portes : un volet ne descend pas tant que sa porte est ouverte.

Hors V1 : profils (vacances ; l'absence est faite en 0.7.0, par version des modes), capteur jours ouvrés / fériés, protection solaire par façade (azimut, température).

## Vocabulaire

| Terme | Anglais (code) | Sens |
| :--- | :--- | :--- |
| Groupe | group | des volets pilotés ensemble |
| Plan | plan | l'ouverture et la fermeture d'un type de jour, et ses événements en plus |
| Événement | event | une ouverture ou une fermeture : déclencheur, position, bornes |
| Événement en plus | extra event | un événement de plus dans un plan, avec son `action` (`open` / `close`) |
| Mode | mode | un ensemble nommé de positions de volets, partagé par tous les groupes ou par certains, appliqué par un événement ou à la main |
| Forcer | force | amener un volet à sa position quel que soit le sens (monter ou baisser) |
| En attente | pending | un volet qui n'a pas encore suivi l'événement en cours (porte ouverte, indisponible) |

## Modèle

```json
{
  "groups": [
    {
      "id": "a1b2c3d4e5f6",
      "name": "Rez-de-chaussée",
      "covers": ["cover.salon", "cover.cuisine"],
      "enabled": true,
      "weekday": {
        "open": { "type": "time", "at": "07:00", "position": 100, "not_before": null, "not_after": null },
        "close": { "type": "sun", "sun": "civil", "offset": 0, "position": 0, "not_before": null, "not_after": "22:00" },
        "extra": [
          { "action": "close", "type": "time", "at": "23:00", "position": 0, "not_before": null, "not_after": null }
        ]
      },
      "weekend": {
        "open": { "type": "sun", "sun": "horizon", "offset": 30, "position": 100, "not_before": "09:00", "not_after": null },
        "close": { "type": "none", "position": 0 }
      },
      "doors": { "cover.salon": ["binary_sensor.baie_vitree"] },
      "positions": { "cover.salon_chats": { "close": 15 } },
      "stagger": 2,
      "random": 0
    }
  ],
  "modes": [
    { "id": "a1b2c3d4e5f6", "name": "Nuit", "groups": null, "positions": { "cover.salon": 0, "cover.chats": 35 }, "away_positions": { "cover.salon": 0, "cover.chats": 0 } }
  ],
  "away": false
}
```

- `type` : `none` (rien d'automatique), `time` (`at`), `sun` (`sun` : `horizon`, `civil`, `nautical`, `astronomical`, `elevation` + `elevation` en degrés ; `offset` en minutes).
- `extra` (0.3.0) : les événements en plus du plan, 8 au plus ; chacun a une `action` (`open` : soleil montant ; `close` : soleil descendant) et un déclencheur `time` ou `sun` (jamais `none`). Absent : aucun. La position propre d'un volet (`positions`) ne s'y applique pas.
- `extra[].action` (0.4.0) : aussi `force` (le volet va à la position quel que soit le sens) ; avec le soleil, `sun_direction` : `rising` | `setting` (défaut). `open` = soleil montant, `close` = descendant.
- `mode` (0.4.0) : sur tout événement, l'id d'un mode ou `null`. Avec un mode, `position` est gardée mais ignorée. À l'enregistrement d'un groupe, le mode doit exister et sa portée contenir le groupe (un groupe nouveau ne vise que des modes `groups: null`).
- `modes[]` (0.4.0) : `name` non vide et unique (casse ignorée), 20 au plus ; `groups` : `null` = tous les groupes (même créés plus tard), sinon une liste d'ids de groupes (vide permise : ne s'applique à rien) ; `positions` : `{volet: 0..100}`, limitées aux volets des groupes de la portée (les autres sont retirés sans erreur). Quand un groupe perd un volet, le volet sort des modes ; quand il est supprimé, son id sort des `groups`. Validation pure : `schedule.validate_mode`.
- `modes[].away_positions` (0.7.0) : la version Absent du mode, mêmes règles que `positions` ; `null` : pas de version Absent (la standard sert toujours) ; `{}` : une version Absent qui ne bouge rien. Clé absente dans `mode/save` : inchangée (ancienne carte). `away` : Absent est actif, pour toute la maison.
- `weekend` à `null` : le week-end suit le plan de la semaine.
- Un volet n'est que dans un groupe.
- `positions` (0.2.0) : la position propre d'un volet, pour `open` et / ou `close` ; elle remplace celle de l'événement (semaine et week-end). Une action absente : la position de l'événement.
- `stagger` : secondes entre deux volets d'un groupe (0–120). `random` : aléa ± minutes (0–60), le même pour un groupe, un jour et une action (hachage), pour que les prochaines heures affichées soient les vraies.

Le stockage (`.storage/plooum_cover_scheduler`) garde aussi `last_run` : par groupe, l'heure du dernier événement appliqué, pour le rattrapage.

## Calcul des heures ([schedule.py](../custom_components/plooum_cover_scheduler/schedule.py))

- `astral` (fourni avec HA), observateur à l'altitude 0 aux coordonnées de HA. Ouverture : soleil montant ; fermeture : soleil descendant. `horizon` utilise `sunrise` / `sunset` d'astral (−0,833°, comme l'intégration `sun`).
- Hauteur jamais atteinte ce jour-là : minuit solaire (soleil toujours au-dessus ; celui d'avant midi pour ouvrir, celui d'après pour fermer), midi solaire (toujours en dessous, nuit polaire).
- Ordre : heure de base → décalage → aléa → bornes. L'aléa d'un événement en plus a son propre tirage (hachage sur `extra-<rang>`).
- Situation à un instant : tous les événements de J−7 à J+8, le dernier passé et les prochains (en tout, ouverture, fermeture).

## Moteur ([engine.py](../custom_components/plooum_cover_scheduler/engine.py))

- Un minuteur par groupe sur le prochain événement ; à son heure, le groupe applique la position à chaque volet (échelonné), puis réarme.
- **Sens** (0.3.0, décision du 2026-12-21) : une ouverture ne baisse jamais un volet, une fermeture ne le monte jamais (`schedule.moves`). Un volet déjà plus ouvert (ou plus fermé) que la position visée n'est pas commandé ; position inconnue : il l'est. Boutons et action `run` compris.
- **Forcer** (0.4.0, décision du 2026-12-21) : trois sens, `open`, `close`, `force` ; `force` bouge dès que la position diffère (`schedule.moves`). Exécuter un mode à la main (bouton, action, `mode/apply`) force par défaut ; les portes retiennent un volet qui descendrait, quel que soit le sens. Un volet absent du mode n'est pas bougé ni mis en attente. `next_open` / `next_close` ne comptent que `open` / `close`.
- **Modes** : supprimer un mode utilisé par un événement, ou le retirer d'un groupe qui l'utilise, est refusé (l'erreur nomme les groupes). Un appareil `Mode <nom>` (identifiant `mode_<id>`) avec un bouton `apply` par mode, créé, renommé et supprimé avec lui. `Scheduler.apply_mode(mode_id, group_id=None, direction="force")` échelonne chaque groupe de la portée comme un événement, sans toucher à `last_run`. Action `plooum_cover_scheduler.apply_mode` (`mode`, `group`, `direction`).
- **Enregistrer un mode** (0.5.0, décision du 2026-12-21) : `schedule.capture_positions(positions, covers, current, fill=True)` met à jour les positions d'un mode avec celles des volets d'un groupe. Les volets du groupe déjà dans le mode prennent leur position actuelle. Si aucun n'y est, tous y entrent, sauf avec `fill=False`. Un volet à `None` garde sa valeur (ou n'entre pas), et les autres groupes ne changent pas. Position actuelle : `current_position` arrondi, sinon `closed` 0 / `open` 100, sinon `None` (indisponible, inconnu, en mouvement, absent). `Scheduler.capture_mode(mode_id, group_id=None)` l'applique à chaque groupe de la portée, ou à un seul qui doit en faire partie. Avec un groupe, `fill` est vrai. Sans groupe, `fill` est faux, sauf si le mode est entièrement vide : un mode partagé qui ne cite que le salon ne doit pas s'étendre à tous les volets des autres groupes. Il enregistre ensuite comme `save_mode` et renvoie le mode. Websocket `mode/capture` (`mode_id`, `group_id`), action `plooum_cover_scheduler.capture_mode` (`mode`, `group`). Pas de nouvelle entité.
- **Plusieurs groupes dans les actions** (0.6.0, décision du 2026-12-21) : `group` de `apply_mode` et `capture_mode` accepte une chaîne ou une liste (`cv.ensure_list`) ; absent ou vide = tous les groupes du mode. L'action résout chaque entrée (`find_group`, doublons ignorés, groupe inconnu = erreur qui le nomme) ; `Scheduler.apply_mode` / `capture_mode` acceptent un id ou une liste d'ids, tous dans la portée du mode (sinon erreur sur le premier hors portée, rien n'est appliqué ni enregistré), et `fill` est vrai dès qu'un groupe est donné. Websocket inchangé.
- **Absent** (0.7.0, décision du 2026-12-24) : `Scheduler.set_away(away)`, par `switch` `away` (appareil `house`) ou websocket `away/set`. `mode_positions(mode)` donne la version en vigueur, lue au moment de bouger chaque volet. Au changement, chaque groupe appelle `switch_version` : si son dernier événement avait un mode (`mode_id`) qui a une version Absent, et si son automatisme est actif, ses volets cités vont en `force` à la version en vigueur (échelonnés, portes respectées). Un volet bougé à la main reste : `placed` garde la position où le moteur a laissé chaque volet (`null` : trouvé ailleurs et laissé là par une ouverture ou une fermeture) ; il suit s'il en est à 3 % au plus, s'il est encore en attente ou en mouvement, ou si le moteur ne l'a jamais bougé (`schedule.still_placed`). Stockage : `away`, et `applied` par groupe (`mode`, `placed`).
- Un volet n'est commandé que s'il n'est pas déjà à la position (`set_cover_position` s'il sait le faire, sinon `open_cover` / `close_cover`).
- **Porte** : si la position visée est plus basse que l'actuelle et qu'une porte liée est `on`, le volet passe en attente (`door`) et bouge quand la porte passe à autre chose que `on`. Un capteur de porte indisponible ne retient pas.
- **Indisponible** : en attente (`unavailable`), bouge à son retour.
- Les attentes durent jusqu'au prochain événement.
- **Rattrapage** au démarrage de HA seulement : si le dernier événement est postérieur à `last_run` et date de moins de 30 min. Un nouveau groupe part de `last_run = maintenant`.
- Enregistrer ou activer un groupe ne bouge rien. Les boutons et l'action `run` appliquent la position du plan du jour (porte comprise) sans toucher à `last_run`.

## API websocket ([websocket.py](../custom_components/plooum_cover_scheduler/websocket.py))

| Type | Paramètres | Résultat |
| :--- | :--- | :--- |
| `plooum_cover_scheduler/get` | — | `{config, status}` (`config` : `{groups, modes, away}` ; `away` absent = moteur antérieur à 0.7.0) |
| `plooum_cover_scheduler/subscribe` | — | événements `{config, status}` à chaque changement |
| `plooum_cover_scheduler/group/save` | `group` (sans `id` : création) | le groupe nettoyé |
| `plooum_cover_scheduler/group/delete` | `group_id` | — |
| `plooum_cover_scheduler/group/run` | `group_id`, `action` (`open` / `close`) | — |
| `plooum_cover_scheduler/mode/save` | `mode` (sans `id` : création) | le mode nettoyé ; refusé si la nouvelle portée exclut un groupe dont un événement l'utilise |
| `plooum_cover_scheduler/mode/delete` | `mode_id` | — ; refusé (erreur qui nomme les groupes) si un événement l'utilise |
| `plooum_cover_scheduler/mode/apply` | `mode_id`, `group_id` (facultatif), `direction` (`open` / `close` / `force`, défaut `force`) | — |
| `plooum_cover_scheduler/away/set` | `away` (booléen) | — |
| `plooum_cover_scheduler/preview` | `group` (non enregistré), `days` (1–31, 7) | `{days: [{date, open, close, extra, sun}]}` (`extra` : liste) : les événements des jours à venir et les heures du soleil (`sunrise`, `sunset`, `civil_dawn`, `civil_dusk`, `nautical_*`, `astronomical_*`, `noon`), pour la frise de la carte |

`status[group_id]` : `state` (dernier événement), `last`, `next`, `next_open`, `next_close` (`{at, action, position, extra, mode}`, `null` si le groupe est coupé ; événements en plus compris), `today` (`{open, close}` : heures du jour de l'ouverture et de la fermeture principales), `today_events` (tous les événements du jour, en plus compris, dans l'ordre), `last_run`, `running` (l'événement en cours d'application), `pending` (`{volet: "door" | "unavailable"}`).

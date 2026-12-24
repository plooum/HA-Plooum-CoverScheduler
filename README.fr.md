# Plooum Cover Scheduler

*[English version](README.md)*

Ouvre et ferme des **groupes de volets** (volets roulants, stores…) de Home Assistant à heure fixe ou selon le **soleil**.

- Un **groupe** pilote un ou plusieurs volets, une pièce ou un étage par exemple.
- Il **s'ouvre** et **se ferme** à heure fixe, ou quand le soleil passe une hauteur : lever / coucher, fin du crépuscule civil, nautique ou astronomique (*nuit noire*), ou n'importe quel angle. Un décalage et des bornes (*pas avant 7 h 30*, *pas après 22 h*) affinent le tout.
- Chaque événement amène les volets à une **position** (100 pour ouvrir et 0 pour fermer par défaut ; 50 pour une chambre entrouverte). Un volet peut avoir sa propre position, comme un volet qui s'arrête à 15 % pour laisser passer les chats.
- **Événements en plus** : un plan peut avoir plusieurs ouvertures et fermetures, pour un volet entrouvert au crépuscule pour laisser rentrer les chats, puis fermé à 23 h.
- **Modes** (0.4.0) : un ensemble nommé de positions de volets (*Nuit*, *Absence*…), partagé par tous les groupes ou par certains seulement. Un événement peut appliquer un mode au lieu d'une position, et un mode peut s'appliquer à la main.
- **Absent** (0.7.0) : un mode peut avoir un second jeu de positions pour quand il n'y a personne. Un seul interrupteur pour toute la maison fait passer les volets d'une version à l'autre.
- Un événement en plus peut aussi **forcer** : il amène les volets à sa position dans un sens comme dans l'autre, en montant ou en baissant.
- Le **week-end** peut avoir son propre plan.
- Un volet retenu par une **porte ouverte** (une baie vitrée) ne descend pas : il se ferme quand la porte se ferme.

Les groupes se règlent dans la **carte de programmation des volets** de [HA-Plooum-Cards](https://github.com/plooum/HA-Plooum-Cards) (bientôt).

## Installation

1. HACS → Intégrations → ⋮ → Dépôts personnalisés → `https://github.com/plooum/HA-Plooum-CoverScheduler`, catégorie *Intégration*. Installez **Plooum Cover Scheduler** et redémarrez Home Assistant.
2. Paramètres → Appareils et services → Ajouter une intégration → **Plooum Cover Scheduler**. Il n'y a rien à régler.

Les heures du soleil utilisent la localisation et le fuseau horaire de Home Assistant (Paramètres → Système → Général).

## Entités

Chaque groupe est un appareil avec :

| Entité | Rôle |
| :--- | :--- |
| `switch.<groupe>_automation` | active ou coupe l'automatisme du groupe ; coupé, ses volets sont laissés tranquilles. Attributs : `state` (le dernier événement, `open` ou `close`), `pending` (les volets qui n'ont pas encore bougé, et pourquoi : `door`, `unavailable`) |
| `sensor.<groupe>_next_opening` | prochaine ouverture du groupe (attribut `position`) |
| `sensor.<groupe>_next_closing` | prochaine fermeture du groupe (attribut `position`) |
| `button.<groupe>_open_now` / `button.<groupe>_close_now` | ouvre ou ferme le groupe tout de suite, aux positions du jour |

Chaque mode est un appareil `Mode <nom>` avec `button.mode_<nom>_apply`, qui applique le mode (en forçant).

La maison a un appareil `Cover scheduler` avec un interrupteur, `switch.cover_scheduler_absent` (son id suit la langue de Home Assistant à sa création : `switch.cover_scheduler_away` en anglais) : actif quand il n'y a personne.

```yaml
# Absent dès que tout le monde est parti
triggers:
  - trigger: state
    entity_id: zone.home
    to: "0"
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.cover_scheduler_absent
```

## Actions

| Action | Données |
| :--- | :--- |
| `plooum_cover_scheduler.run` | `group` : nom du groupe, `action` : `open` (ouvrir) ou `close` (fermer) |
| `plooum_cover_scheduler.capture_mode` | `mode` : nom ou id du mode, `group` (facultatif) : un groupe du mode, ou une liste. Enregistre dans le mode les positions actuelles des volets. Sans `group`, seulement les volets que le mode cite déjà (un mode entièrement vide prend tous ceux de ses groupes) ; avec `group`, les volets de ces groupes qu'il cite déjà, ou tous s'il n'en cite aucun. Un volet indisponible garde sa valeur |
| `plooum_cover_scheduler.apply_mode` | `mode` : nom ou id du mode, `group` (facultatif) : un groupe du mode, ou une liste, `direction` (facultatif) : `open`, `close` ou `force` (par défaut) |

```yaml
# Fermer le rez-de-chaussée quand l'alarme est mise
action: plooum_cover_scheduler.run
data:
  group: Rez-de-chaussée
  action: close
```

```yaml
# Une carte bouton : un toucher applique le mode « Evening », un appui long y enregistre
# les positions actuelles des volets du rez-de-chaussée et de la chambre (après confirmation)
type: custom:ha-plooum-button-card
name: Evening
tap_action:
  action: perform-action
  perform_action: plooum_cover_scheduler.apply_mode
  data:
    mode: Evening
    group:
      - Ground floor
      - Bedroom
hold_action:
  action: perform-action
  perform_action: plooum_cover_scheduler.capture_mode
  data:
    mode: Evening
    group:
      - Ground floor
      - Bedroom
  confirmation: true
```

## Fonctionnement

- Les volets ne bougent **qu'aux événements**. Un volet bougé à la main reste où il est jusqu'au prochain événement ; enregistrer ou activer un groupe ne bouge rien.
- **Une ouverture ne baisse jamais un volet, une fermeture ne le monte jamais** : un volet déjà plus ouvert que la position de l'ouverture (ou plus fermé que celle de la fermeture) reste où il est. Un volet fermé à la main avant une fermeture partielle au crépuscule reste fermé. Il en va de même pour les boutons *ouvrir / fermer maintenant* et l'action `run`.
- **Événements en plus** (0.3.0) : jusqu'à 8 par plan, chacun une ouverture ou une fermeture avec sa propre heure ou son événement solaire, ses bornes et sa position. Ils suivent les mêmes règles ; la position propre d'un volet ne vaut que pour l'ouverture et la fermeture principales du plan. Les capteurs de prochaine ouverture et fermeture les comptent.
- **Forcer** (0.4.0) : un événement en plus `force`, et un mode appliqué à la main (bouton, action, sens par défaut), amènent un volet à sa position dans un sens comme dans l'autre. Avec le soleil, un événement `force` a un `sun_direction`, `rising` (montant) ou `setting` (descendant, par défaut). Les capteurs de prochaine ouverture et fermeture ne comptent que les événements `open` et `close`.
- **Modes** (0.4.0) : 20 au plus, chacun avec un nom unique et des positions pour les volets de ses groupes ; un volet que le mode ne cite pas n'est pas bougé par lui. Un événement avec un mode ignore sa propre position. Un mode ne peut pas être supprimé, ni retiré à un groupe, tant qu'un événement de ce groupe l'applique. Quand un groupe perd un volet ou est supprimé, les modes l'oublient. Les portes retiennent un volet qui descendrait, forcé ou non.
- **Absent** (0.7.0) : tant qu'Absent est actif, tout ce qui applique un mode (événement, bouton, action) utilise sa version Absent s'il en a une, sinon sa version standard. Un volet que la version Absent ne cite pas n'est pas bougé par elle. Activer ou couper Absent amène tout de suite les volets à l'autre version du dernier mode appliqué à leur groupe, dans un sens comme dans l'autre, portes respectées ; sauf ceux bougés à la main depuis (à plus de 3 % de là où le programmateur les a laissés), et les groupes dont l'automatisme est coupé ou dont le dernier événement était une simple position. Enregistrer un mode ne bouge rien. `capture_mode` enregistre dans la version en vigueur. Absent et le dernier mode appliqué survivent à un redémarrage.
- **Événements solaires** : l'ouverture suit le soleil qui se lève, la fermeture le soleil qui se couche. Lever et coucher : le haut du soleil passe l'horizon ; les crépuscules finissent (ou les aubes commencent) quand le soleil est à 6° (civil : il faut allumer), 12° (nautique) ou 18° (astronomique : nuit noire) sous l'horizon. Quand le soleil n'atteint pas la hauteur ce jour-là (pas de nuit astronomique en juin dans le nord de la France), l'événement a lieu quand il s'en approche le plus : au minuit solaire (vers 1 h 50 à Paris en juin). Une borne *pas après* l'évite.
- Le décalage (± minutes) s'applique aux événements solaires, puis les bornes.
- **Aléa** (± 60 minutes au plus, par groupe) : les événements bougent un peu chaque jour, pour une maison qui a l'air habitée pendant les absences. Les prochaines heures affichées en tiennent déjà compte.
- **Échelonnement** (secondes, par groupe) : les volets d'un groupe bougent l'un après l'autre.
- **Portes** : un volet peut être lié à des capteurs de porte (`binary_sensor`, `input_boolean`, ouverts quand ils sont *on*). Tant que l'un est ouvert, le volet ne descend pas (il peut toujours monter) ; il bouge dès que les portes se ferment, jusqu'au prochain événement.
- Un volet **indisponible** à un événement bouge dès qu'il revient, jusqu'au prochain événement.
- **Position d'un volet** : optionnelle, pour l'ouverture, la fermeture ou les deux ; elle remplace la position de l'événement pour ce volet, en semaine comme le week-end.
- Les volets sans position s'ouvrent pour toute position au-dessus de 0 et se ferment à 0.
- **Après un redémarrage**, un événement manqué depuis moins de 30 minutes est appliqué ; les plus anciens non.
- Les heures suivent le fuseau horaire de Home Assistant.

## Développement

La carte parle au moteur par l'API websocket décrite dans [docs/CONCEPTION.md](docs/CONCEPTION.md). Tests : `python -m unittest discover tests` (il faut `astral`, fourni avec Home Assistant). Le Home Assistant de développement de [HA-Plooum-Cards](https://github.com/plooum/HA-Plooum-Cards) lie cette intégration depuis un clone à côté de lui et crée deux groupes de test.

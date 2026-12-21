# Plooum Cover Scheduler

*[English version](README.md)*

Ouvre et ferme des **groupes de volets** (volets roulants, stores…) de Home Assistant à heure fixe ou selon le **soleil**.

- Un **groupe** pilote un ou plusieurs volets, une pièce ou un étage par exemple.
- Il **s'ouvre** et **se ferme** à heure fixe, ou quand le soleil passe une hauteur : lever / coucher, fin du crépuscule civil, nautique ou astronomique (*nuit noire*), ou n'importe quel angle. Un décalage et des bornes (*pas avant 7 h 30*, *pas après 22 h*) affinent le tout.
- Chaque événement amène les volets à une **position** (100 pour ouvrir et 0 pour fermer par défaut ; 50 pour une chambre entrouverte). Un volet peut avoir sa propre position, comme un volet qui s'arrête à 15 % pour laisser passer les chats.
- **Événements en plus** : un plan peut avoir plusieurs ouvertures et fermetures, pour un volet entrouvert au crépuscule pour laisser rentrer les chats, puis fermé à 23 h.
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

## Actions

| Action | Données |
| :--- | :--- |
| `plooum_cover_scheduler.run` | `group` : nom du groupe, `action` : `open` (ouvrir) ou `close` (fermer) |

```yaml
# Fermer le rez-de-chaussée quand l'alarme est mise
action: plooum_cover_scheduler.run
data:
  group: Rez-de-chaussée
  action: close
```

## Fonctionnement

- Les volets ne bougent **qu'aux événements**. Un volet bougé à la main reste où il est jusqu'au prochain événement ; enregistrer ou activer un groupe ne bouge rien.
- **Une ouverture ne baisse jamais un volet, une fermeture ne le monte jamais** : un volet déjà plus ouvert que la position de l'ouverture (ou plus fermé que celle de la fermeture) reste où il est. Un volet fermé à la main avant une fermeture partielle au crépuscule reste fermé. Il en va de même pour les boutons *ouvrir / fermer maintenant* et l'action `run`.
- **Événements en plus** (0.3.0) : jusqu'à 8 par plan, chacun une ouverture ou une fermeture avec sa propre heure ou son événement solaire, ses bornes et sa position. Ils suivent les mêmes règles ; la position propre d'un volet ne vaut que pour l'ouverture et la fermeture principales du plan. Les capteurs de prochaine ouverture et fermeture les comptent.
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

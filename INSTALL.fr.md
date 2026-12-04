# Installer Bouée

[English](INSTALL.md) · **Français** · [Deutsch](INSTALL.de.md) · [Italiano](INSTALL.it.md)

**Traduction du document de référence : la version anglaise ([INSTALL.md](INSTALL.md)) fait foi.**
En cas d'écart, c'est elle qui décrit le comportement réel.

Bouée est une application **derrière un proxy d'authentification**. Elle ne gère ni mot de
passe ni session : elle lit l'identité que le proxy lui transmet dans des en-têtes. C'est ce
qui rend le cloisonnement fiable — et c'est le seul point à comprendre avant de commencer.

---

## 1. Ce qu'il faut

- Docker avec Compose.
- Un **proxy d'authentification** devant l'application : Authelia, authentik, oauth2-proxy,
  Keycloak, Traefik + ForwardAuth… N'importe lequel, tant qu'il pose un en-tête avec le nom
  de l'utilisateur.
- Un nom d'hôte et, si l'accès est extérieur, un certificat.

Rien d'autre : ni base de données à installer, ni gestionnaire de paquets, ni réseau
particulier.

## 2. Essayer en deux minutes

Sans proxy, sans compte, avec des données d'exemple :

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

Ouvrir <http://localhost:8000>. On arrive directement dans l'interface, en tant que S.A.V.

> **Le mode démo désactive l'authentification.** Il n'affecte que les requêtes qui
> n'apportent aucune identité : si un proxy en fournit une, elle est utilisée normalement.
> Ne jamais l'activer sur une instance joignable depuis l'extérieur.

## 3. Installation normale

```bash
git clone <dépôt> bouee && cd bouee
cp .env.example .env
```

Éditer `.env` — les trois variables qui comptent :

```ini
BOUEE_HOST=assistance.mondomaine.tld     # l'adresse publique
BOUEE_TLS_MAIN=mondomaine.tld            # domaine du certificat (wildcard)
BOUEE_TLS_SANS=*.mondomaine.tld
SAV_GROUPS=sav,admins                    # qui voit TOUS les fils
```

Puis :

```bash
docker compose up -d
```

Les images viennent de `ghcr.io/reyju2300`. Pour construire depuis les sources à la place — pour
lire et auditer le code, ou sur une plateforme sans image publiée :

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

L'application écoute sur le port **8000, non publié**. Elle n'est joignable que par le proxy,
sur un réseau Docker dédié.

## 4. Variables

Toutes sont lues au démarrage. Seules `BOUEE_ROOT`, `BOUEE_HOST` et `SAV_GROUPS` sont
obligatoires.

| Variable | Défaut | Rôle |
|---|---|---|
| `BOUEE_ROOT` | — | chemin de la stack sur l'hôte (contexte de build et volume `data/`) |
| `BOUEE_HOST` | — | nom public, utilisé dans la règle du routeur |
| `SAV_GROUPS` | `sav` | groupes qui voient tous les guichets, séparés par des virgules |
| `BOUEE_DB` | `/data/bouee.db` | fichier SQLite (créé et migré automatiquement) |
| `PORT` | `8000` | port d'écoute interne |
| `BOUEE_HDR_USER` | `Remote-User` | en-tête portant l'identifiant |
| `BOUEE_HDR_GROUPS` | `Remote-Groups` | en-tête portant les groupes |
| `BOUEE_HDR_NAME` | `Remote-Name` | en-tête portant le nom affiché |
| `BOUEE_HDR_EMAIL` | `Remote-Email` | en-tête portant l'adresse (stockée, non utilisée) |
| `BOUEE_BOXES` | `sav\|Le S.A.V.\|sav,admins` | guichets : `id\|libellé\|groupes`, séparés par `;` |
| `BOUEE_TOPICS` | jeu français | étiquettes d'amorçage : `id\|libellé`, séparées par `;` |
| `BOUEE_LANGUES` | `en` | langues proposées, séparées par des virgules ; la première sert de repli (`fr,de,it,en`) |
| `BOUEE_ACCUSE_DELAI_S` | `5` | secondes ajoutées à la date de l'accusé, pour que la personne voie d'abord son propre message (0 = immédiat, 300 maximum) |
| `BOUEE_TITRE` | `Bouée` | titre affiché dans les pages |
| `BOUEE_DASHBOARD_URL` | vide | tableau de bord d'où l'on vient (bouton retour de `/notifs`) |
| `BOUEE_HOST_PUBLIC` | `BOUEE_HOST` | base des liens envoyés dans les notifications |
| `BOUEE_TLS_MAIN` / `BOUEE_TLS_SANS` | — | domaine du certificat et ses alias |
| `BOUEE_NET` / `OBS_NET` | `edge_bouee` / `obs_net` | noms des réseaux Docker |
| `BOUEE_DEMO` | vide | `1` = accès sans authentification (voir § 2) |

**`BOUEE_TOPICS` ne sert qu'à amorcer une base neuve.** Ensuite, les étiquettes se gèrent
dans `/config`, réservé au S.A.V. — ajout, renommage, suppression, et **import d'un fichier JSON**.

L'import accepte trois formes, et n'écrase jamais rien :

```json
["Imprimante", "NAS"]
```

```json
[{"id": "domotique", "label": "Domotique"}]
```

```json
{"etiquettes": ["Imprimante", "NAS"]}
```

Les étiquettes dont le libellé ou l'identifiant existe déjà sont **ignorées**, jamais renommées :
importer un fichier ne peut pas modifier une étiquette en service. 40 étiquettes au maximum,
2 caractères au minimum par libellé.

Un bouton **Exporter** produit le même format, directement réimportable : c'est le modèle le plus
sûr, puisqu'il vient de la liste réelle. Un exemple est versionné dans `exemples/etiquettes.json`
(côté dépôt), et le format est décrit dans le README.

C'est le moyen de partager un jeu d'étiquettes entre deux installations, ou de versionner le sien
dans un dépôt. Le compteur affiché à droite de chaque étiquette donne deux chiffres distincts —
`2 cas · 12 messages` — pour savoir ce qu'une suppression retirerait.

## 5. Derrière Authelia

C'est le cas de référence. Authelia en `forwardAuth` répond avec quatre en-têtes que le proxy
recopie sur la requête : `Remote-User`, `Remote-Groups`, `Remote-Name`, `Remote-Email`.

Deux points d'attention :

- **Vider les en-têtes entrants avant de les poser.** Un client mal intentionné qui envoie
  son propre `Remote-User` ne doit pas être cru. Un middleware qui supprime les `Remote-*`
  doit passer **avant** l'authentification (Traefik : `strip-remote-headers`).
- **Bloquer tout ce qui n'est pas authentifié**, y compris `/health` si l'instance est
  exposée. `/health` ne renvoie que `ok` et ne lit aucune donnée, mais il révèle l'existence
  du service.

Pour un autre fournisseur, seuls les noms d'en-têtes changent :

```ini
# authentik
BOUEE_HDR_USER=X-authentik-username
BOUEE_HDR_GROUPS=X-authentik-groups
BOUEE_HDR_NAME=X-authentik-name
BOUEE_HDR_EMAIL=X-authentik-email

# oauth2-proxy
BOUEE_HDR_USER=X-Forwarded-User
BOUEE_HDR_GROUPS=X-Forwarded-Groups
BOUEE_HDR_NAME=X-Forwarded-User
BOUEE_HDR_EMAIL=X-Forwarded-Email

# Keycloak
BOUEE_HDR_USER=X-Forwarded-User
BOUEE_HDR_GROUPS=X-Forwarded-Groups
BOUEE_HDR_NAME=X-Forwarded-Preferred-Username
BOUEE_HDR_EMAIL=X-Forwarded-Email
```

## 6. Secrets

Aucun secret n'est nécessaire au fonctionnement de base : l'identité vient du proxy. Si vous
ajoutez plus tard un jeton machine (agent), ne le mettez **pas** dans `.env` : ce fichier est
lisible par les scripts et copié dans les sauvegardes. Utilisez un secret Docker monté sur
`/run/secrets/…` et une variable qui donne le chemin du fichier.

## 7. Sauvegarder et restaurer

Tout tient dans `data/bouee.db`, en mode WAL. L'exception, ce sont les photos jointes : leurs octets
vivent dans `data/pieces/`, hors de la base, et sont archivés à part
(`bouee-<date>.pieces.tar.age`). La sauvegarde est **chiffrée avec age** :
seule la clé publique reste sur le serveur, la clé privée vit dans un coffre-fort, hors du
NAS. C'est la seule disposition qui protège aussi le scénario « le NAS disparaît » — sinon
la clé brûle avec la sauvegarde.

### 7.1 Fabriquer sa clé (une seule fois, hors du NAS)

Sur votre poste, pas sur le serveur :

```bash
age-keygen -o bouee-cle.txt        # affiche « Public key: age1… »
```

- La **clé publique** (`age1…`) va dans `bouee-age.pub`, à la racine de la stack.
  Ce n'est **pas** un secret : elle sert à chiffrer, on peut la publier. Inutile d'en faire
  une variable secrète ou un secret Docker — et surtout inutile d'y mettre la clé privée, qui
  n'a rien à faire sur cette machine.
- La **clé privée** (`bouee-cle.txt`) va dans votre gestionnaire de mots de passe. Elle ne
  doit jamais résider sur le NAS, ni dans un dépôt, ni dans une sauvegarde.

`age` doit être disponible : `sudo apt install age` (Debian/Ubuntu), `pacman -S age` (Arch), ou
le binaire statique déposé dans `bin/age` et `bin/age-keygen` — les scripts cherchent d'abord dans
`bin/`, puis dans le `PATH`. Les binaires ne sont pas versionnés : ils pèsent 8 Mo et se
retéléchargent sur <https://github.com/FiloSottile/age/releases>.

### 7.2 Sauvegarder

Deux voies, au choix. **Par le conteneur** (recommandé : tout est déclaré dans le compose, rien
à installer sur l'hôte) :

```bash
docker compose run --rm sauvegarde
```

Le service porte `profiles: ["outils"]`, donc un `docker compose up -d` ne le démarre jamais. Il
n'a **aucun réseau**, son système de fichiers est en lecture seule, et le volume de la base est
monté en lecture seule. `BOUEE_SORTIE` désigne le dossier de réception, `BOUEE_GARDER` le nombre
d'archives conservées.

Ce qu'il fait : un **instantané SQLite cohérent sans arrêter le service** (l'API de sauvegarde de
SQLite l'est même pendant les écritures), une vérification de l'intégrité et du nombre de messages
**avant** de chiffrer, puis l'archivage et la rotation.

**Inutile d'arrêter Bouée.** L'arrêt ne protégerait de rien et couperait le S.A.V. le temps de
l'opération. Il conserve les 14 dernières archives
(`BOUEE_GARDER` pour changer).

Surchargeables : `BOUEE_SAUVE_DIR` (destination), `BOUEE_AGE_PUB`, `AGE_BIN`, `BOUEE_ROOT`.

### 7.3 Vérifier — le geste qu'on oublie

À faire **depuis votre poste**, pas depuis le NAS : la clé privée n'a aucune raison de
descendre sur le serveur.

```bash
scp utilisateur@serveur:/chemin/vers/sauvegardes/bouee-2026-11-26_2030.db.age .
./outils/bouee-verifier-archive.sh bouee-2026-11-26_2030.db.age
```

Le script déchiffre dans un dossier temporaire, contrôle l'intégrité, le schéma et les
comptes, puis jette le clair.

Si `scp` répond `No such file or directory` alors que le fichier existe à l'arrivée, c'est le
serveur qui refuse SFTP — fréquent sur les NAS, où l'accès est cloisonné. Le tunnel SSH passe :

```bash
ssh utilisateur@serveur "cat /chemin/vers/sauvegardes/bouee-2026-11-26_2030.db.age" > bouee-2026-11-26_2030.db.age
```

La clé est cherchée dans `$BOUEE_AGE_KEY`, sinon dans
`~/.config/bouee/age.key`.

**À faire régulièrement** : une sauvegarde jamais rouverte est une sauvegarde dont on ignore
tout, et une archive chiffrée dont la clé est perdue ne se découvre qu'au pire moment.

### 7.3 bis Vérifier sans sortir la clé : le cas du serveur

Si vous préférez tout faire sur place, `bouee-restauration.sh <archive>` (sans `--vers`)
déchiffre et contrôle, mais il exige `BOUEE_AGE_KEY` : copier la clé sur le NAS le temps de
l'opération, puis la supprimer. La vérification locale ci-dessus évite ce transit.

### 7.4 Restaurer

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /chemin/bouee-2026-11-26_2030.db.age --vers data/bouee.db
docker compose start bouee
```

L'ancienne base est conservée sous `bouee.db.avant-restauration-<horodatage>`, **avec ses
fichiers `-wal` et `-shm` s'ils existaient**, et ceux-ci sont retirés avant l'installation :
sans cela, un `-wal` résiduel rejoue l'ancienne base par-dessus la nouvelle, et la restauration
semble réussir sans rien restaurer. Le script
rétablit le propriétaire (uid 10001) : sans cela, l'application démarre puis échoue à la
première écriture. Vérifier ensuite `/health`.

Le schéma est versionné (`PRAGMA user_version`) et migré automatiquement au démarrage :
restaurer une vieille base est le chemin normal, pas une exception.

### 7.5 Restaurer les photos

L'archive des photos se restaure séparément, dans son propre dossier — jamais par-dessus la base :

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /chemin/bouee-2026-11-26_2030.pieces.tar.age --vers-pieces data/pieces
docker compose start bouee
```

Le script reconnaît le suffixe `.pieces.tar.age`, **refuse tout chemin hors de `pieces/`** et
rétablit le propriétaire (uid 10001). Restaurer la base seule reste valable : les fils reviennent,
et une photo dont le fichier manque répond 404 — le fil reste lisible.

## 8. Mettre à jour

```bash
docker compose pull
docker compose up -d
```

Les migrations s'appliquent seules. **Sauvegarder avant**, et garder le tag de l'image
précédente (le compose le porte) : c'est le retour arrière.

## 9. Brancher un agent

Un agent — n8n, un script, un modèle local, Claude Code — peut répondre aux conversations à la
place du S.A.V. **Un jeton par agent**, créé dans **Paramètres → Agents**. Il s'affiche une seule
fois : seule son empreinte SHA-256 est conservée, donc il ne peut pas être réaffiché. Perdu, on en
crée un autre.

### Ce que le jeton limite

| Champ | Effet |
|---|---|
| `boxes` | les boîtes que l'agent peut **voir** — vide = toutes |
| `topics` | les étiquettes qu'il **traite** — vide = toutes |
| `can_close` | autorise la clôture d'un sujet |

Un agent ne peut ni créer, ni lister, ni révoquer d'autres jetons : ce sont des actions du S.A.V.
humain. La révocation coupe l'accès immédiatement, sans redémarrage.

### La boucle

```
1. GET  /api/unanswered                    → ce qui attend une réponse
2. GET  /api/conversations/<id>/messages   → lire le fil
3. POST /api/conversations/<id>/messages   → répondre  {"body": "..."}
```

```bash
curl -s -H "Authorization: Bearer <jeton>" https://bouee.exemple.tld/api/unanswered
```

```bash
curl -s -X POST -H "Authorization: Bearer <jeton>" -H "Content-Type: application/json" -d '{"body": "Je regarde ça."}' https://bouee.exemple.tld/api/conversations/12/messages
```

**Polling, pas de webhook** : l'agent interroge à son rythme. Bouée n'a aucune URL à connaître, et
l'agent peut être éteint sans conséquence — c'est ce qui rend le branchement identique depuis n8n,
un cron bash ou un modèle local.

`BOUEE_TOKEN` (variable d'environnement) est désormais un **jeton d'amorçage** : il n'est accepté
que tant qu'aucun jeton nommé n'existe, ce qui permet de piloter une installation neuve avant que
quiconque ait ouvert Réglages. Dès qu'un jeton y est créé, la variable est refusée — `401`, sans
redémarrage — et le journal de démarrage le dit. Un jeton révoqué dans Réglages le reste donc, même
si la même valeur traîne dans l'environnement.

## 10. Notifications par mail

Prévenir l'utilisateur quand le S.A.V. répond. **Désactivé par défaut**, et le mode simulation est
actif en plus : rien ne sort du NAS tant que quelqu'un ne l'a pas demandé explicitement.

**Qui reçoit quoi est un choix personnel.** L'interrupteur ci-dessous décide si du courrier quitte
l'instance ; ensuite, chaque personne décide dans Réglages s'il lui parvient — un choix vide suit
l'instance. Le S.A.V. dispose du même réglage, et n'est convoqué que pour les boîtes qu'il lit.

Un membre du S.A.V. reçoit un mail par cas et par série de réponses non lues : jamais un par message,
et jamais pour un cas auquel il vient de répondre — écrire vaut lire.

| Réglage (`/config`) | Valeurs |
|---|---|
| Notifications par mail | activé / désactivé |
| Contenu | `résumé` (générique + lien) / `complet` (texte réel du message) |
| Quand | `tout` (une fois par série de réponses non lues) · `première et clôture` · `jamais` |
| Mode simulation | écrit dans le journal, n'envoie rien |
| Texte « le S.A.V. répond » | personnalisable, variables `{sujet}` et `{lien}` |
| Texte « conversation close » | idem |
| Texte du résumé | idem |
| Signature | ajoutée au bas du mail, vide par défaut |

Les quatre textes sont vides de sens tant qu'on ne les adapte pas : « Le S.A.V. » n'a de contenu que
sur une installation donnée. Les remplacer est la première chose à faire après avoir activé les
notifications. L'objet, lui, suit `BOUEE_TITRE` — `[Bouée]`, `[Assistance Maison]`, selon le nom
donné à l'instance.

Côté serveur, dans `.env` : `BOUEE_SMTP_HOST`, `BOUEE_SMTP_PORT`, `BOUEE_SMTP_USER`,
`BOUEE_SMTP_FROM`. Le **mot de passe** va dans `secrets.env`, à côté du compose — il est injecté par
`env_file` et n'apparaît ni dans `.env`, ni en base. Le fichier `secrets.env` peut rester vide : le
compose démarre quand même, et l'envoi est désactivé par défaut.

```
# secrets.env
BOUEE_SMTP_PASSWORD=...
```

Le mail part de `BOUEE_SMTP_FROM`, avec l'objet préfixé `[Bouée]`. **Un mail par série de réponses non lues**, jamais deux fois pour le même message
(`notifications.message_id` est unique). Un mail est une convocation, pas un compte rendu :
si l'utilisateur n'a pas encore lu la réponse précédente, rien ne repart — trois messages
écrits d'affilée ne font qu'un seul mail. La clôture, elle, notifie toujours. Si l'utilisateur n'a pas d'adresse,
rien n'est envoyé et l'événement est journalisé — la réponse est enregistrée quoi qu'il arrive.

**En contenu « complet », le texte du message quitte le NAS en clair** (et transite par le serveur
SMTP). C'est un choix ; il est rappelé dans l'interface, au-dessus de la case.

## 11. Intégrer dans un tableau de bord

Trois URL servent n'importe quel dashboard (Dashy, Homepage, une page perso), sans logique
propre :

| URL | Contenu |
|---|---|
| `/embed/banner` | les annonces actives, avec « J'ai compris » |
| `/embed/bell` | une pastille 44 × 44 avec le nombre d'éléments à lire |
| `/notifs` | la page que la cloche ouvre |
| `/api/notifs` | les mêmes données en JSON |

Deux précautions si vous les affichez dans une `<iframe>` :

- **`X-Frame-Options`** : les vues embarquées doivent être servies par une chaîne qui
  n'interdit pas le cadrage, sinon la page reste blanche sans erreur serveur.
- **Une iframe capte les clics de sa zone, même vide.** Ne la posez pas au-dessus d'éléments
  cliquables.

## 11 bis. Supervision (optionnel)

Bouée peut publier des métriques Prometheus. C'est **optionnel** : une
installation normale n'en a pas besoin, et rien ne démarre sans qu'on le demande.

Le service `exporter` porte `profiles: ["supervision"]`, donc un `docker compose
up -d` ordinaire l'ignore. Pour l'activer :

1. créer un réseau que Prometheus partage avec Bouée — par défaut `obs_net` :
   `docker network create obs_net` (ou indiquer un réseau existant dans `OBS_NET`) ;
2. décommenter `COMPOSE_PROFILES=supervision` dans `.env`, ou passer
   `docker compose --profile supervision up -d`.

L'exporteur écoute sur le port **9101**, en texte Prometheus, à l'adresse
`bouee-exporter:9101/metrics`. Il ne parle pas à l'application : il lit
`data/bouee.db` **en lecture seule** (il en copie le fichier, il n'y écrit
jamais), et aucun port n'est publié sur l'hôte.

Métriques utiles, toutes préfixées `bouee_` : `threads_total` (fils ouverts),
`conversations_total{box,status}`, `unanswered_threads`, `oldest_unanswered_seconds`
(l'ancienneté de l'attente la plus longue), `messages_total{role}`,
`messages_auto_total` (accusés d'ouverture et clôtures automatiques — ce que
`role="sav"` compte sans le dire), `messages_last_hour`, `messages_by_topic`,
`notifications_total{mode}` (mails tracés, `reel` ou `simulation`),
`last_notification_seconds` (âge du dernier mail tracé ; la série est **absente**
quand aucun mail n'a jamais été tracé), `database_bytes`. Plus une jauge à part,
`bouee_exporter_up`, qui vaut 0 quand l'exporteur ne parvient plus à lire la base :
c'est elle qui distingue « Bouée muette » de « exporteur muet », que `up == 0`
ne verrait pas.

Exemple de saisie Prometheus :

```yaml
  - job_name: bouee
    static_configs:
      - targets: ["bouee-exporter:9101"]
```

## 12. Dépannage

| Symptôme | Cause probable |
|---|---|
| Toutes les pages répondent `404 {"error": "page absente"}` | fichiers statiques introuvables : vérifier que `static/` est à côté de `app.py`, ou définir `BOUEE_INDEX` |
| `401 {"error": "non authentifié"}` partout | le proxy ne pose pas les en-têtes, ou les noms ne correspondent pas (`BOUEE_HDR_*`) |
| L'interface s'affiche mais tout échoue | l'identité arrive sur les pages mais pas sur `/api/*` : vérifier que le proxy couvre bien tous les chemins |
| Un utilisateur voit les fils d'un autre | `SAV_GROUPS` trop large : il contient un groupe que ce compte possède |
| Le conteneur s'arrête avec `read_only` | une écriture hors `/data` ou `/tmp` ; `PYTHONDONTWRITEBYTECODE=1` est indispensable |
| Un port « déjà utilisé » au démarrage | une ancienne instance tourne encore : `docker ps`, ou `ss -ltnp` si vous lancez hors Docker |

## 13. Ce que Bouée ne fait pas

- Pas de mot de passe, pas de compte, pas de 2FA : c'est le travail du proxy.
- Pas de **mail entrant** : on ne crée pas un cas en écrivant à une adresse. Les mails sortent,
  ils n'entrent pas.
- Pas de chiffrement de la base : les messages sont en clair dans le fichier SQLite, et les photos
  en clair dans `data/pieces/`.
- Pas de canal direct entre deux utilisateurs : tout passe par un guichet.

Ces choix sont documentés plutôt que contournés — les ajouter changerait le modèle de
sécurité, pas seulement une option.

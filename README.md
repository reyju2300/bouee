# Bouée

Un fil de support privé entre les habitants d'un foyer et la personne qui s'en occupe.
Chaque utilisateur ouvre ses sujets, le S.A.V. les voit tous, personne ne voit le fil d'un
autre. Fait maison, sans dépendance, dans un seul conteneur.

- **Un fil par sujet, jamais partagé.** Le cloisonnement est une clause SQL, pas une règle
  d'interface.
- **L'identité vient du proxy d'authentification** (Authelia, authentik, oauth2-proxy,
  Keycloak…). Bouée ne gère ni mot de passe, ni session, ni compte.
- **Aucune dépendance** : bibliothèque standard Python seule. Pas de `pip`, pas de `npm`,
  une image de 60 Mo.
- **La base est un fichier SQLite**, créé et migré automatiquement au premier lancement.
- **Des vues embarquables** (`/embed/banner`, `/embed/bell`, `/notifs`) pour afficher les
  annonces et les messages en attente dans n'importe quel tableau de bord.
- **Un exporteur Prometheus optionnel** pour la supervision.

## Démarrage rapide

```bash
cp .env.example .env      # puis adapter BOUEE_HOST et les variables de domaine
docker compose up -d --build
```

L'application écoute sur le port 8000, sans le publier : elle attend un proxy devant elle
qui pose les en-têtes d'identité. Voir **[INSTALL.md](INSTALL.md)**.

Pour voir l'interface sans installer de proxy :

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data bouee:latest
```

puis <http://localhost:8000>. Le mode démo ne doit **jamais** être activé sur une instance
accessible depuis l'extérieur : il donne l'accès sans authentification.

## Ce que ça fait

| Pour l'utilisateur | Pour le S.A.V. |
|---|---|
| ouvrir un sujet (objet + étiquette) | voir tous les guichets qu'il couvre |
| suivre ses conversations, y revenir | répondre, étiqueter, archiver |
| recevoir un accusé à l'ouverture | clore un cas, avec message final |
| lire les annonces diffusées | diffuser une annonce, la retirer |
| chercher dans ses échanges | chercher partout, archives comprises |
| — | brancher un agent (n8n, script, modèle) par jeton, avec ses boîtes et ses étiquettes |

## Langues

L'interface parle **français, allemand, italien et anglais**. Une installation neuve démarre en
anglais seul — rien à configurer, et le sélecteur de langue reste invisible tant qu'il n'y a qu'une
langue :

```yaml
BOUEE_LANGUES=fr,de,it,en
```

L'ordre compte : la première langue est celle de repli, servie à qui n'a pas de préférence
utilisable. Chaque personne choisit la sienne depuis la roue de l'en-tête ; elle est enregistrée
côté serveur, et c'est elle qui décide de la langue des mails qu'elle recevra.

**Pas de romanche.** Le rumantsch grischun n'est couvert par aucun moteur de traduction, et une
interface à moitié juste serait pire que pas d'interface. Le fichier `rm.json` n'existe pas : une
langue non déclarée dans `BOUEE_LANGUES` est refusée par l'API.

Les textes personnalisables (accusé, clôture, mails) existent **par langue**, dans `/config` :
six textes × quatre langues, présentés en onglets. Laisser un champ vide fait utiliser le texte
intégré, déjà traduit. Écrire dans un champ fige ce texte, dans cette langue, pour tout le monde —
c'est un choix d'administrateur, pas une traduction automatique.

## Étiquettes

Les étiquettes classent les cas. La liste est **fermée** — c'est ce qui la rend comptable et
filtrable — et s'édite dans `/config`, réservé au S.A.V. : ajout, renommage, suppression, et
import/export d'un fichier JSON.

Le format n'a rien de standard : c'est celui de Bouée. Trois formes sont acceptées à l'import,
et **un import ne renomme jamais une étiquette existante** — les doublons sont ignorés.

```json
["Imprimante", "NAS"]
```

```json
[{"id": "domotique", "label": "Domotique"}]
```

```json
{"etiquettes": [{"id": "connexion", "label": "Connexion / comptes"}]}
```

`id` est facultatif : sans lui, il est dérivé du libellé (`Connexion / comptes` → `connexion`).
Il sert d'identifiant stable dans l'historique — le renommer après coup n'est pas prévu.

Le plus simple est de partir de l'existant : **`Exporter`** dans `/config` produit exactement le
format que **`Importer`** accepte. Un exemple complet est versionné dans
[`exemples/etiquettes.json`](exemples/etiquettes.json).

## Documentation

- **[INSTALL.md](INSTALL.md)** — installation, variables, reverse proxy, sauvegarde, mise à jour.
- Le code de service est un seul fichier, `app/app.py`, commenté en français.
- Les tests vivent dans `tests/` et ne touchent jamais une base de production :
  chaque script démarre son instance sur une base jetable.

## Licence

MIT — voir [LICENSE](LICENSE).

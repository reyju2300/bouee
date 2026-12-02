# Bouée

[English](README.md) · **Français** · [Deutsch](README.de.md) · [Italiano](README.it.md)


Un fil de support **privé** entre des personnes et l'équipe qui les aide.
Chacun ouvre ses sujets, l'équipe les voit tous, personne ne voit le fil d'un autre.

**Un seul conteneur. Zéro dépendance. 26 Mo de mémoire.**

Fait pour les petites structures qui n'ont pas envie d'installer un centre d'appel pour
répondre à cinquante personnes : une association, une TPE, un collectif, une copropriété,
un homelab partagé avec la famille et les amis.

---

## Le problème qu'il évite

Les outils de ticketing établis — osTicket, Zammad, FreeScout, GLPI — sont conçus pour des
centres d'appel. Pour deux personnes qui répondent à cinquante adhérents, ils demandent un
serveur web, une base de données serveur, souvent plusieurs conteneurs, des gigaoctets de
mémoire et une mise à jour à surveiller.

Bouée part de l'autre bout : **la personne qui répond n'a pas besoin d'un outil de gestion de
parc, elle a besoin de voir les demandes et d'y répondre.**

## Ce qui le distingue

- **Aucune dépendance à installer.** Bibliothèque standard Python seule : pas de `pip`, pas de
  `npm`, pas de base serveur, pas de cache, pas de file de messages. Une image et un fichier
  de base de données.
- **Un cloisonnement qui n'est pas décoratif.** Séparer les fils n'est pas une règle
  d'affichage : c'est une clause SQL. Un utilisateur qui devine une URL ne lit rien de plus.
- **L'identité vient d'ailleurs.** Bouée ne gère ni mot de passe, ni session, ni inscription :
  il lit les en-têtes posés par ton proxy d'authentification (Authelia, authentik,
  oauth2-proxy, Keycloak). Tu n'as pas un annuaire de plus à tenir.
- **Une base, plus les photos.** `bouee.db`. Elle se sauvegarde à chaud, sans arrêter le service,
  et se chiffre avec `age` — clé publique sur le serveur, clé privée nulle part sur le serveur. Les
  photos jointes vivent hors de la base, dans `data/pieces/`, et ont leur propre archive chiffrée.
- **Quatre langues**, interface et e-mails : français, allemand, italien, anglais. Chaque
  personne choisit la sienne dans Réglages, et reçoit ses mails dans cette langue.
- **Chacun décide de ce qui lui parvient.** Sa langue, si les mails de l'équipe arrivent, et si
  l'ouverture d'un cas lui envoie un accusé. Vide veut dire « comme l'instance décide ».
- **Il se branche dans ce que tu as déjà** : vues embarquables pour un tableau de bord,
  exporteur Prometheus optionnel, API à jeton pour un agent.

## En chiffres (mesuré, pas estimé)

| | |
|---|---|
| Code de service | 2 985 lignes, un fichier, commenté |
| Mémoire au repos | **26 Mo** |
| Base vide | **108 Ko**, un fichier SQLite |
| Dépendances Python | **0** (12 imports, tous dans la bibliothèque standard) |
| Langues | 4 (FR, DE, IT, EN) |
| Assertions de test | **578** |

## Fonctionnalités

**Pour la personne qui écrit**
- ouvrir un sujet : objet, étiquette, message
- joindre une photo — trombone, collage ou glisser-déposer : redimensionnée dans le navigateur,
  EXIF supprimé, 4 Mio au maximum. À l'ouverture d'un cas, et quand le S.A.V. en ouvre un
- accusé de réception automatique, à l'ouverture
- suivre ses conversations, y revenir, y répondre
- retrouver un échange par recherche, archives comprises
- lire les annonces de l'équipe
- choisir sa langue dans Réglages ; elle est retenue et sert aussi pour ses mails
- choisir si les mails de l'équipe lui parviennent, et si l'ouverture d'un cas lui envoie un accusé
- un cas clos reste dans sa liste tant qu'il n'a pas lu le message de clôture — une clôture ne
  disparaît pas
- un avertissement au-dessus du champ : ne jamais y écrire de mot de passe ni de clé en clair

**Pour l'équipe qui répond**
- voir toutes les demandes de ses boîtes, avec l'ancienneté de l'attente
- répondre, étiqueter, clore avec un message final
- clôture manuelle, ou automatique après N jours d'inactivité
- archives paginées, recherche sur tout l'historique
- diffuser une annonce, la retirer
- un mail par cas et par série de réponses non lues — jamais trois mails pour une conversation,
  et seulement vers les personnes qui l'ont demandé et lisent cette boîte

**Pour l'exploitation**
- conteneur en système de fichiers **lecture seule**, uid non privilégié, aucun port publié
- sauvegarde chiffrée à chaud + script de **restauration vérifiée** (il contrôle l'intégrité,
  le schéma et les comptes avant d'installer)
- exporteur Prometheus optionnel, sept métriques utiles
- API à jeton pour brancher un agent (n8n, script, modèle) : chaque jeton porte ses boîtes,
  ses étiquettes et son droit de clore — jamais plus
- **un agent le dit.** Ses réponses portent une pastille « agent IA » permanente, et une mention à
  sa première réponse le nomme. Les deux sont dessinées depuis le rôle en base, jamais depuis le
  texte : l'agent ne peut pas les retirer
- migration de schéma automatique au démarrage

## Ce qu'il ne fait pas

Autant le dire avant que tu l'installes :

- **pas d'autres pièces jointes que les photos** : JPEG, PNG et WebP, 4 Mio, redimensionnées dans le
  navigateur ; pas d'autres fichiers, pas de mise en forme riche
- **pas de compte ni de mot de passe** : il faut un proxy d'authentification devant, c'est une
  brique et non un produit autonome
- **pas de mail entrant** : on ne crée pas un cas en écrivant à une adresse ; les mails partent,
  ils n'arrivent pas
- **pas de SLA, pas de planification, pas d'équipes multiples** : une instance, une équipe
- **pas de haute disponibilité** : un processus, une base fichier. C'est un choix, pas un oubli
- **la base est en clair sur le disque** : ce sont les sauvegardes qui sont chiffrées
- **pas d'application mobile** : le web, en responsive

Volumétrie : à l'aise pour quelques dizaines à quelques centaines de personnes et une équipe de
réponse de une à cinq personnes. Ce n'est pas un centre d'appel — pour ça, prends Zammad.

## Démarrage rapide

```bash
cp .env.example .env      # adapter BOUEE_HOST et les variables de domaine
docker compose up -d
```

L'application écoute sur le port 8000 **sans le publier** : elle attend un proxy devant elle qui
pose les en-têtes d'identité. Voir **[INSTALL.fr.md](INSTALL.fr.md)**.

Pour l'essayer en une commande — sans proxy, sans `.env`, rien d'autre à configurer :

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

puis <http://localhost:8000>. Le mode démo ne doit **jamais** être activé sur une instance
accessible depuis l'extérieur : il donne l'accès sans authentification.

## Captures

![Côté personne — ses propres cas](captures/1-utilisateur.png)
![Côté S.A.V. — une seule liste, tous les cas](captures/2-sav.png)
![Les réglages, en français](captures/3-config-fr.png)
![Une photo jointe au fil](captures/4-photo.png)

## Langues

```yaml
BOUEE_LANGUES=fr,de,it,en
```

L'ordre compte : la première langue est celle de repli. Une installation neuve démarre en anglais
seul, et le sélecteur reste invisible tant qu'il n'y a qu'une langue. Chaque personne choisit la
sienne dans Réglages ; elle est enregistrée côté serveur.

Les textes personnalisables (accusé, clôture, mails) existent **par langue**, dans `/config` :
laisser un champ vide utilise le texte intégré, déjà traduit. La page de paramètres est traduite elle aussi : libellés, aides et compteurs.

## Étiquettes

La liste est **fermée** — c'est ce qui la rend comptable et filtrable — et s'édite dans
`/config` : ajout, renommage, suppression, import/export JSON. Trois formes sont acceptées à
l'import, et **un import ne renomme jamais une étiquette existante** : les doublons sont ignorés.

Le plus simple est de partir de l'existant : **`Exporter`** produit exactement le format que
**`Importer`** accepte. Un exemple est versionné dans
[`exemples/etiquettes.json`](exemples/etiquettes.json).

## Documentation

- **[INSTALL.fr.md](INSTALL.fr.md)** — installation, variables, reverse proxy, sauvegarde, supervision,
  mise à jour.
- **[CHANGELOG.md](CHANGELOG.md)** — ce qui a changé, version par version.
- `app/app.py` — tout le service, un seul fichier, commenté.

## Licence

MIT — voir [LICENSE](LICENSE).

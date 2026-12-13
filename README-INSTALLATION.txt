MA PHOTO, MON TABLEAU — SITE AVEC COMMANDE, STRIPE ET GENERATION PDF

CONTENU
- Site vitrine avec l'exemple fourni du chien.
- Formulaire de commande : coordonnées, format A4/A3, détail, photo.
- Paiement Stripe Checkout en paiement ponctuel.
- Stockage privé des photos et commandes dans Cloudflare R2.
- Webhook Stripe : après confirmation du paiement, génération d'un PDF et envoi par e-mail via Resend.
- Algorithme initial de segmentation couleur, contours et numérotation des zones.

TARIFS A CONFIGURER DANS STRIPE
- A4 : 6,90 EUR TTC
- A3 : 9,90 EUR TTC
Créer deux produits/prix ponctuels dans Stripe et recopier leurs identifiants price_... dans STRIPE_PRICE_A4 et STRIPE_PRICE_A3.

DEPLOIEMENT
Ce paquet est une application Python (FastAPI), pas un simple site statique Cloudflare Pages.
Il peut être déployé sur Render (configuration render.yaml) ou un hébergeur Python compatible.
Le site et l'API sont servis par la même application. Le stockage des photos reste dans R2 privé.

VARIABLES D'ENVIRONNEMENT A CONFIGURER SUR L'HEBERGEUR
APP_URL=https://votre-domaine.fr
STRIPE_SECRET_KEY=sk_test_... (commencer impérativement en mode test)
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PRICE_A4=price_...
STRIPE_PRICE_A3=price_...
R2_ACCOUNT_ID=...
R2_ACCESS_KEY_ID=...
R2_SECRET_ACCESS_KEY=...
R2_BUCKET=nom-du-bucket-prive
RESEND_API_KEY=re_...
EMAIL_FROM=commandes@votre-domaine.fr (domaine expéditeur vérifié dans Resend)

STRIPE WEBHOOK
Créer un endpoint Stripe vers https://votre-domaine.fr/api/stripe-webhook
Événement à écouter : checkout.session.completed
Copier le secret de signature whsec_... dans STRIPE_WEBHOOK_SECRET.

A FAIRE AVANT OUVERTURE AU PUBLIC
- Connecter et vérifier le compte Stripe, le domaine e-mail Resend, l'hébergeur et le bucket R2.
- Ajouter mentions légales, CGV, politique de confidentialité et coordonnées de contact.
- Vérifier les prix TTC, la TVA applicable et les obligations de facturation avec un professionnel.
- Effectuer des commandes test complètes (paiement, génération PDF, réception e-mail).
- Contrôler manuellement la qualité des zones : la segmentation automatique peut créer des régions trop petites ou des numéros difficiles à lire selon les photos. L'algorithme livré est une première version technique, pas une garantie de qualité commerciale.
- Prévoir un mécanisme de reprise des commandes en cas d'échec du traitement après paiement. Pour un lancement, surveiller les logs et commandes R2.
- Définir une durée de conservation des photos et leur suppression automatique.

SECURITE
- Ne jamais communiquer ni publier les secrets Stripe, R2 ou Resend.
- Utiliser d'abord les clés Stripe de test.
- Le webhook vérifie la signature Stripe avant de générer le PDF.
- Les objets R2 ne sont pas publics.
- Le PDF est envoyé en pièce jointe ; aucun lien public vers la photo n'est exposé.

LIMITES CONNUES
La génération PDF fonctionne avec Pillow/NumPy/SciPy/ReportLab, mais doit être testée et améliorée sur plusieurs types de photos. Les tarifs et identifiants Stripe ne sont pas actifs tant que les secrets et Price IDs ne sont pas configurés. Le projet n'est pas publié sur internet par ce paquet.

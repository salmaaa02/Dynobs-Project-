# Request to the Proxmox administrator (copy, adapt, send)

## English

Subject: Proxmox access for a research project (observability, I3S)

Hello,

For my research project on dynamic observability (supervised by <coordinator>), I need a small
testing area on the Proxmox cluster. I would like:

1. A **resource pool** (for example `dynobs-lab`) for my VMs, so I only see and touch my own guests.
2. **Two API tokens**, limited to that pool:
   - read-only (privileges `VM.Audit`, `VM.Monitor`, `Sys.Audit`, `Datastore.Audit`, `Pool.Audit`),
     used by a monitoring tool to list guests and read their IP addresses through the guest agent;
   - write (VM management in the pool), used by Terraform to create and delete test VMs.
   I have a script that creates both (`lab/proxmox-setup.sh`) and can send it for review.
3. Quota for about **10 to 20 small guests** (1 vCPU, 512 MB each) plus **one monitoring VM**
   (2 vCPU, 4 GB, 20 GB disk).
4. A **network** where: the monitoring VM can reach the Proxmox API (port 8006); the monitoring VM
   can reach the test guests on port 9100 (metrics); the guests get addresses by DHCP.
5. The **API URL and the TLS certificate** (or its CA), and the **storage** and **bridge** names.
6. Internet access (or a local mirror) from the monitoring VM for packages and container images.

Is there a rule on VM ID ranges, naming, or resource limits that I should follow?
Thank you,
<name>

## Français

Objet : Accès Proxmox pour un projet de recherche (observabilité, I3S)

Bonjour,

Pour mon projet de recherche sur l'observabilité dynamique (encadré par <coordinateur>), j'ai
besoin d'un petit espace de test sur le cluster Proxmox. Je souhaiterais :

1. Un **pool de ressources** (par exemple `dynobs-lab`) pour mes VM, afin de ne voir et ne toucher
   que mes propres machines.
2. **Deux jetons d'API**, limités à ce pool :
   - lecture seule (privilèges `VM.Audit`, `VM.Monitor`, `Sys.Audit`, `Datastore.Audit`,
     `Pool.Audit`), utilisé par un outil de supervision pour lister les machines et lire leurs
     adresses IP via l'agent invité ;
   - écriture (gestion des VM du pool), utilisé par Terraform pour créer et supprimer des VM de test.
   J'ai un script qui crée les deux (`lab/proxmox-setup.sh`) et je peux vous l'envoyer pour relecture.
3. Un quota pour environ **10 à 20 petites machines** (1 vCPU, 512 Mo chacune) plus **une VM de
   supervision** (2 vCPU, 4 Go, disque de 20 Go).
4. Un **réseau** où : la VM de supervision peut joindre l'API Proxmox (port 8006) ; elle peut
   joindre les machines de test sur le port 9100 (métriques) ; les machines obtiennent leur
   adresse par DHCP.
5. L'**URL de l'API et le certificat TLS** (ou son autorité), ainsi que les noms du **stockage** et
   du **pont réseau**.
6. Un accès Internet (ou un miroir local) depuis la VM de supervision pour les paquets et les
   images de conteneurs.

Y a-t-il des règles sur les plages d'identifiants de VM, les noms ou les limites de ressources ?
Merci,
<nom>

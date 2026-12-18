// SPDX-License-Identifier: MIT
pragma solidity ^0.8.34;

/**
 * Passeport numerique de vehicule.
 * Les donnees personnelles et les documents complets restent hors chaine.
 * La blockchain conserve uniquement des identifiants pseudonymises et des empreintes.
 */
contract PasseportVehicule {
    // Le role Proprietaire est conserve pour compatibilite mais n'est plus exige :
    // la propriete est portee par le passeport lui-meme (champ proprietaire).
    enum Role {
        Aucun,
        Proprietaire,
        Garage,
        Assureur,
        CentreControle,
        ConstructeurImportateur
    }

    enum TypeEvenement {
        Creation,
        Entretien,
        Reparation,
        ControleTechnique,
        Accident,
        RemplacementPiece,
        Cession,
        Exportation,
        MiseAJourDonnees,
        Autre
    }

    struct Vehicule {
        address proprietaire;
        bytes32 empreinteDonnees; // Empreinte globale du passeport
        uint256 dateCreation;
        uint256 dateMiseAJour;
        uint256 kilometrageKm;
        address proprietaireEnAttente;
        bytes32 empreinteActeCessionEnAttente;
        bytes32 nouvelleEmpreinteEnAttente;
        uint256 expirationTransfert;
        bool existe;
    }

    struct Evenement {
        TypeEvenement typeEvenement;
        bytes32 empreinteDonnees;
        bytes32 empreinteDocument;
        uint256 dateEvenement;
        address auteur;
        uint256 kilometrageKm;
    }

    uint256 public constant DUREE_VALIDITE_TRANSFERT = 7 days;

    address public administrateur;
    mapping(address => mapping(Role => bool)) private roles;
    mapping(bytes32 => Vehicule) private vehicules;
    mapping(bytes32 => address) private createurPasseport;
    mapping(bytes32 => Evenement[]) private historique;
    bytes32[] private listeVehicules;

    event RoleModifie(address indexed compte, Role role, bool actif);
    event AdministrationTransferee(address indexed ancienAdministrateur, address indexed nouvelAdministrateur);
    event PasseportEnregistre(bytes32 indexed idVehicule, address indexed proprietaire, bytes32 empreinteDonnees);
    event ProprietaireInitialAssocie(bytes32 indexed idVehicule, address indexed proprietaire);
    event DonneesVehiculeModifiees(bytes32 indexed idVehicule, bytes32 nouvelleEmpreinte);
    event EvenementAjoute(bytes32 indexed idVehicule, uint256 indexed indexEvenement, TypeEvenement typeEvenement, address indexed auteur);
    event TransfertDemande(bytes32 indexed idVehicule, address indexed ancienProprietaire, address indexed nouveauProprietaire, uint256 expiration);
    event TransfertEffectue(bytes32 indexed idVehicule, address indexed ancienProprietaire, address indexed nouveauProprietaire);
    event TransfertAnnule(bytes32 indexed idVehicule);

    modifier seulementAdministrateur() {
        require(msg.sender == administrateur, "Acces reserve a l'administrateur");
        _;
    }

    modifier vehiculeExistant(bytes32 idVehicule) {
        require(vehicules[idVehicule].existe, "Vehicule inexistant");
        _;
    }

    modifier seulementProprietaire(bytes32 idVehicule) {
        require(vehicules[idVehicule].proprietaire == msg.sender, "Vous n'etes pas le proprietaire");
        _;
    }

    constructor() {
        administrateur = msg.sender;
    }

    // L'administrateur gere les comptes et les roles, mais ne declare pas les operations metier.
    function definirRole(address compte, Role role, bool actif) external seulementAdministrateur {
        require(compte != address(0), "Adresse invalide");
        require(role != Role.Aucun, "Role invalide");
        roles[compte][role] = actif;
        emit RoleModifie(compte, role, actif);
    }
    function definirRolesEnLot(
    address[] calldata comptes,
    Role[] calldata rolesListe,
    bool[] calldata actifs
    ) external seulementAdministrateur {
    require(
        comptes.length == rolesListe.length &&
        comptes.length == actifs.length,
        "Longueurs differentes"
    );
    require(comptes.length > 0, "Lot vide");
    require(comptes.length <= 50, "Lot trop grand");

    for (uint256 i = 0; i < comptes.length; i++) {
        require(comptes[i] != address(0), "Adresse invalide");
        require(rolesListe[i] != Role.Aucun, "Role invalide");

        roles[comptes[i]][rolesListe[i]] = actifs[i];
        emit RoleModifie(comptes[i], rolesListe[i], actifs[i]);
        }
   }

    function verifierRole(address compte, Role role) external view returns (bool) {
        return roles[compte][role];
    }

    function transfererAdministration(address nouvelAdministrateur) external seulementAdministrateur {
        require(nouvelAdministrateur != address(0), "Adresse invalide");
        address ancien = administrateur;
        administrateur = nouvelAdministrateur;
        emit AdministrationTransferee(ancien, nouvelAdministrateur);
    }

    // Le passeport est cree par le constructeur (vehicule neuf, proprietaire facultatif)
    // ou par un garage agree (vehicule deja en circulation, proprietaire obligatoire).
    function enregistrerVehicule(
        bytes32 idVehicule,
        address proprietaire,
        bytes32 empreinteDonnees,
        uint256 kilometrageInitial
    ) external {
        bool constructeur = roles[msg.sender][Role.ConstructeurImportateur];
        bool garage = roles[msg.sender][Role.Garage];
        require(constructeur || garage, "Enregistrement non autorise");
        require(constructeur || proprietaire != address(0), "Proprietaire requis");
        require(idVehicule != bytes32(0), "Identifiant invalide");
        require(!vehicules[idVehicule].existe, "Vehicule deja enregistre");
        require(empreinteDonnees != bytes32(0), "Empreinte invalide");

        vehicules[idVehicule] = Vehicule({
            proprietaire: proprietaire,
            empreinteDonnees: empreinteDonnees,
            dateCreation: block.timestamp,
            dateMiseAJour: block.timestamp,
            kilometrageKm: kilometrageInitial,
            proprietaireEnAttente: address(0),
            empreinteActeCessionEnAttente: bytes32(0),
            nouvelleEmpreinteEnAttente: bytes32(0),
            expirationTransfert: 0,
            existe: true
        });
        createurPasseport[idVehicule] = msg.sender;

        listeVehicules.push(idVehicule);
        _ajouterHistorique(
            idVehicule,
            TypeEvenement.Creation,
            empreinteDonnees,
            bytes32(0),
            kilometrageInitial
        );

        emit PasseportEnregistre(idVehicule, proprietaire, empreinteDonnees);
    }

    function associerProprietaireInitial(bytes32 idVehicule, address proprietaire)
        external vehiculeExistant(idVehicule)
    {
        require(msg.sender == createurPasseport[idVehicule], "Createur non autorise");
        require(roles[msg.sender][Role.ConstructeurImportateur], "Constructeur non autorise");
        require(vehicules[idVehicule].proprietaire == address(0), "Proprietaire deja associe");
        require(proprietaire != address(0), "Adresse invalide");
        vehicules[idVehicule].proprietaire = proprietaire;
        vehicules[idVehicule].dateMiseAJour = block.timestamp;
        emit ProprietaireInitialAssocie(idVehicule, proprietaire);
    }

    // Correction de donnees initiales : operation reservee au constructeur/importateur.
    function modifierEmpreinteDonnees(
        bytes32 idVehicule,
        bytes32 nouvelleEmpreinte
    ) external vehiculeExistant(idVehicule) {
        require(roles[msg.sender][Role.ConstructeurImportateur], "Constructeur non autorise");
        require(nouvelleEmpreinte != bytes32(0), "Empreinte invalide");

        Vehicule storage v = vehicules[idVehicule];
        v.empreinteDonnees = nouvelleEmpreinte;

        _ajouterHistorique(
            idVehicule,
            TypeEvenement.MiseAJourDonnees,
            nouvelleEmpreinte,
            bytes32(0),
            v.kilometrageKm
        );
        emit DonneesVehiculeModifiees(idVehicule, nouvelleEmpreinte);
    }

    function _autoriseAjoutEvenement(
        bytes32 idVehicule,
        TypeEvenement typeEvenement
    ) internal view returns (bool) {
        if (
            typeEvenement == TypeEvenement.Entretien ||
            typeEvenement == TypeEvenement.Reparation ||
            typeEvenement == TypeEvenement.RemplacementPiece
        ) {
            return roles[msg.sender][Role.Garage];
        }

        if (typeEvenement == TypeEvenement.ControleTechnique) {
            return roles[msg.sender][Role.CentreControle];
        }

        if (typeEvenement == TypeEvenement.Accident) {
            return roles[msg.sender][Role.Assureur];
        }

        if (typeEvenement == TypeEvenement.Autre) {
            return roles[msg.sender][Role.Garage];
        }

        // Exportation et autres types : non autorises par ce contrat.
        return false;
    }

    /**
     * L'application calcule la nouvelle empreinte globale du passeport apres
     * mise a jour de ses donnees hors chaine et la transmet ici.
     * L'empreinte d'evenement et celle du document restent independantes.
     */
    function ajouterEvenement(
        bytes32 idVehicule,
        TypeEvenement typeEvenement,
        bytes32 empreinteEvenement,
        bytes32 empreinteDocument,
        uint256 nouveauKilometrage,
        bytes32 nouvelleEmpreinteGlobale
    ) external vehiculeExistant(idVehicule) {
        Vehicule storage v = vehicules[idVehicule];

        require(
            typeEvenement != TypeEvenement.Creation &&
            typeEvenement != TypeEvenement.Cession &&
            typeEvenement != TypeEvenement.MiseAJourDonnees,
            "Type reserve"
        );
        require(_autoriseAjoutEvenement(idVehicule, typeEvenement), "Action non autorisee");
        require(empreinteEvenement != bytes32(0), "Empreinte evenement invalide");
        require(nouvelleEmpreinteGlobale != bytes32(0), "Empreinte globale invalide");
        require(nouveauKilometrage >= v.kilometrageKm, "Kilometrage inferieur a l'ancien");

        v.kilometrageKm = nouveauKilometrage;
        v.empreinteDonnees = nouvelleEmpreinteGlobale;

        _ajouterHistorique(
            idVehicule,
            typeEvenement,
            empreinteEvenement,
            empreinteDocument,
            nouveauKilometrage
        );

        emit DonneesVehiculeModifiees(idVehicule, nouvelleEmpreinteGlobale);
    }

    function _ajouterHistorique(
        bytes32 idVehicule,
        TypeEvenement typeEvenement,
        bytes32 empreinteDonnees,
        bytes32 empreinteDocument,
        uint256 kilometrage
    ) internal {
        Vehicule storage v = vehicules[idVehicule];
        uint256 index = historique[idVehicule].length;

        historique[idVehicule].push(Evenement({
            typeEvenement: typeEvenement,
            empreinteDonnees: empreinteDonnees,
            empreinteDocument: empreinteDocument,
            dateEvenement: block.timestamp,
            auteur: msg.sender,
            kilometrageKm: kilometrage
        }));

        v.dateMiseAJour = block.timestamp;
        emit EvenementAjoute(idVehicule, index, typeEvenement, msg.sender);
    }

    function demanderTransfert(
        bytes32 idVehicule,
        address nouveauProprietaire,
        bytes32 empreinteActeCession,
        bytes32 nouvelleEmpreinteGlobale
    ) external vehiculeExistant(idVehicule) seulementProprietaire(idVehicule) {
        Vehicule storage v = vehicules[idVehicule];

        require(v.proprietaireEnAttente == address(0), "Transfert deja en attente");
        require(
            nouveauProprietaire != address(0) && nouveauProprietaire != msg.sender,
            "Nouveau proprietaire invalide"
        );
        require(empreinteActeCession != bytes32(0), "Empreinte acte invalide");
        require(nouvelleEmpreinteGlobale != bytes32(0), "Empreinte globale invalide");

        v.proprietaireEnAttente = nouveauProprietaire;
        v.empreinteActeCessionEnAttente = empreinteActeCession;
        v.nouvelleEmpreinteEnAttente = nouvelleEmpreinteGlobale;
        v.expirationTransfert = block.timestamp + DUREE_VALIDITE_TRANSFERT;

        emit TransfertDemande(
            idVehicule,
            msg.sender,
            nouveauProprietaire,
            v.expirationTransfert
        );
    }

    function accepterTransfert(bytes32 idVehicule)
        external
        vehiculeExistant(idVehicule)
    {
        Vehicule storage v = vehicules[idVehicule];

        require(v.proprietaireEnAttente != address(0), "Aucun transfert en attente");
        require(msg.sender == v.proprietaireEnAttente, "Vous n'etes pas le destinataire");
        require(block.timestamp <= v.expirationTransfert, "Demande de transfert expiree");

        address ancienProprietaire = v.proprietaire;
        address nouveauProprietaire = msg.sender;
        bytes32 hashCession = keccak256(abi.encode(
            idVehicule,
            ancienProprietaire,
            nouveauProprietaire,
            v.empreinteActeCessionEnAttente
        ));
        bytes32 hashDocument = v.empreinteActeCessionEnAttente;

        v.proprietaire = nouveauProprietaire;
        v.empreinteDonnees = v.nouvelleEmpreinteEnAttente;
        v.proprietaireEnAttente = address(0);
        v.empreinteActeCessionEnAttente = bytes32(0);
        v.nouvelleEmpreinteEnAttente = bytes32(0);
        v.expirationTransfert = 0;

        _ajouterHistorique(
            idVehicule,
            TypeEvenement.Cession,
            hashCession,
            hashDocument,
            v.kilometrageKm
        );

        emit DonneesVehiculeModifiees(idVehicule, v.empreinteDonnees);
        emit TransfertEffectue(idVehicule, ancienProprietaire, nouveauProprietaire);
    }

    function annulerTransfert(bytes32 idVehicule)
        external
        vehiculeExistant(idVehicule)
        seulementProprietaire(idVehicule)
    {
        Vehicule storage v = vehicules[idVehicule];
        require(v.proprietaireEnAttente != address(0), "Aucun transfert en attente");

        v.proprietaireEnAttente = address(0);
        v.empreinteActeCessionEnAttente = bytes32(0);
        v.nouvelleEmpreinteEnAttente = bytes32(0);
        v.expirationTransfert = 0;

        emit TransfertAnnule(idVehicule);
    }

    // N'importe quel compte peut nettoyer une demande arrivee a expiration.
    function nettoyerTransfertExpire(bytes32 idVehicule)
        external
        vehiculeExistant(idVehicule)
    {
        Vehicule storage v = vehicules[idVehicule];
        require(v.proprietaireEnAttente != address(0), "Aucun transfert en attente");
        require(block.timestamp > v.expirationTransfert, "Transfert non expire");

        v.proprietaireEnAttente = address(0);
        v.empreinteActeCessionEnAttente = bytes32(0);
        v.nouvelleEmpreinteEnAttente = bytes32(0);
        v.expirationTransfert = 0;

        emit TransfertAnnule(idVehicule);
    }

    function verifierEmpreinteVehicule(
        bytes32 idVehicule,
        bytes32 empreinteCalculee
    ) external view returns (bool) {
        if (!vehicules[idVehicule].existe) return false;
        return vehicules[idVehicule].empreinteDonnees == empreinteCalculee;
    }

    function verifierEmpreinteEvenement(
        bytes32 idVehicule,
        uint256 index,
        bytes32 empreinteCalculee
    ) external view returns (bool) {
        if (!vehicules[idVehicule].existe || index >= historique[idVehicule].length) {
            return false;
        }
        return historique[idVehicule][index].empreinteDonnees == empreinteCalculee;
    }

    function verifierEmpreinteDocument(
        bytes32 idVehicule,
        uint256 index,
        bytes32 empreinteDocument
    ) external view returns (bool) {
        if (!vehicules[idVehicule].existe || index >= historique[idVehicule].length) {
            return false;
        }
        return historique[idVehicule][index].empreinteDocument == empreinteDocument;
    }

    function recupererVehicule(bytes32 idVehicule)
        external
        view
        vehiculeExistant(idVehicule)
        returns (
            address proprietaire,
            bytes32 empreinteDonnees,
            uint256 dateCreation,
            uint256 dateMiseAJour,
            uint256 kilometrageKm,
            address proprietaireEnAttente,
            uint256 expirationTransfert
        )
    {
        Vehicule storage v = vehicules[idVehicule];
        return (
            v.proprietaire,
            v.empreinteDonnees,
            v.dateCreation,
            v.dateMiseAJour,
            v.kilometrageKm,
            v.proprietaireEnAttente,
            v.expirationTransfert
        );
    }

    function nombreEvenements(bytes32 idVehicule)
        external
        view
        vehiculeExistant(idVehicule)
        returns (uint256)
    {
        return historique[idVehicule].length;
    }

    function recupererEvenement(bytes32 idVehicule, uint256 index)
        external
        view
        vehiculeExistant(idVehicule)
        returns (
            TypeEvenement typeEvenement,
            bytes32 empreinteDonnees,
            bytes32 empreinteDocument,
            uint256 dateEvenement,
            address auteur,
            uint256 kilometrageKm
        )
    {
        require(index < historique[idVehicule].length, "Evenement inexistant");
        Evenement storage e = historique[idVehicule][index];
        return (
            e.typeEvenement,
            e.empreinteDonnees,
            e.empreinteDocument,
            e.dateEvenement,
            e.auteur,
            e.kilometrageKm
        );
    }

    function nombreVehicules() external view returns (uint256) {
        return listeVehicules.length;
    }

    function recupererIdentifiantVehicule(uint256 index) external view returns (bytes32) {
        require(index < listeVehicules.length, "Index invalide");
        return listeVehicules[index];
   }
}

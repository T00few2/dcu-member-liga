/** Texts shown on /info and repeated in /llms.txt. Change them here only. */

export const PARTICIPATION_RULES: { title: string; text: string }[] = [
    {
        title: 'Registrering af højde og vægt',
        text: 'Deltagere skal være registreret med korrekt højde og vægt på deres profil samt i Zwift, så Watt/kg udregnes korrekt i spillet.',
    },
    {
        title: 'Tilslutning af profil',
        text: 'Husk at forbinde din Zwift- og Strava-konto (begge er påkrævet) i dine brugerindstillinger her på siden, før du tilmelder dig et løb.',
    },
];

export const SEASON_JERSEY_INTRO =
    'I hver division kan tre sæsontrøjer bæres, men en rytter kører kun i én. '
    + 'Rækkefølgen er førertrøje, bjergtrøje og spurttrøje. Har rytteren optjent en lavere trøje, '
    + 'går den til næste rytter i den stilling. På sæsonstillingen vises den trøje, rytteren har '
    + 'optjent men ikke kører i, halvgennemsigtig. Kvindestillingen tildeler ikke sæsontrøjer.';

export const SEASON_JERSEY_COPY = {
    individual: { title: 'Førertrøje', line: 'Divisionens fører kører i denne trøje.' },
    kom: {
        title: 'Bjergtrøje',
        line: 'KOM-føreren kører i denne trøje, medmindre rytteren allerede kører i førertrøjen.',
    },
    sprint: {
        title: 'Spurttrøje',
        line: 'Sprintføreren kører i denne trøje, medmindre rytteren allerede kører i fører- eller bjergtrøjen.',
    },
} as const;

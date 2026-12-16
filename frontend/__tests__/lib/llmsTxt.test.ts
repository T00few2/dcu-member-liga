import { describe, expect, it } from 'vitest';
import { SEASON_JERSEY_INTRO } from '@/lib/infoCopy';
import { buildLlmsTxt, type LlmsLeagueSettings, type LlmsStageRace } from '@/lib/llmsTxt';

const settings: LlmsLeagueSettings = {
    gracePeriod: 35,
    finishPoints: [50, 40, 30],
    sprintPoints: [10, 6, 2],
    leagueRankPoints: [25, 20, 15],
    seasonBestResultsCount: 0,
    weightVerificationValidDays: 30,
    ligaCategories: [
        { name: '1. Division', upper: null, requiresVerification: true },
        { name: '2. Division', upper: 2200, requiresVerification: false },
        { name: '3. Division', upper: 1900, requiresVerification: false },
    ],
};

const stageRaces: LlmsStageRace[] = [
    { id: 'tour', name: 'Forårstouren', seasonClass: 'tour', bestRacesCount: 4, stages: [{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'd' }, { id: 'e' }] },
    { id: 'c1', name: 'Klassiker 1', seasonClass: 'wt_classic' },
    { id: 'c2', name: 'Klassiker 2', seasonClass: 'wt_classic' },
];

describe('buildLlmsTxt', () => {
    it('describes live categories and dual recording instead of a fixed A–D league', () => {
        const text = buildLlmsTxt({
            siteUrl: 'https://www.dansk-ecykling.dk',
            settings,
            stageRaces,
        });

        expect(text).toContain('1. Division: vELO ≥ 2200');
        expect(text).toContain('verifikation kræves');
        expect(text).toContain('Verifikation er obligatorisk i 1. Division.');
        expect(text).toContain('Ryttere i 1. Division skal bruge en godkendt hometrainer eller dual recording');
        expect(text).toContain('### Dual recording');
        expect(text).toContain('Under Verifikation vælger rytteren, hvordan filen normalt leveres');
        expect(text).toContain('Optag i browseren (eksperimentelt)');
        expect(text).toContain('Upload en FIT-fil (eksperimentelt)');
        expect(text).toContain('du kan stadig blive bedt om at uploade turen til Strava');
        expect(text).not.toContain('ikke for nogen kategorier');
        expect(text).not.toContain('A, B, C, D');
        expect(text).not.toContain('Zwift Racing Score');
        expect(text).not.toContain('forårsperioden');
    });

    it('states that dual recording is not required only when no category flags it', () => {
        const text = buildLlmsTxt({
            siteUrl: 'https://www.dansk-ecykling.dk',
            settings: {
                ...settings,
                ligaCategories: settings.ligaCategories?.map((cat) => ({ ...cat, requiresVerification: false })),
            },
            stageRaces,
        });

        expect(text).toContain('Ingen af de aktuelle kategorier har verifikation slået til.');
    });

    it('uses the published season, including when every result counts', () => {
        const text = buildLlmsTxt({
            siteUrl: 'https://www.dansk-ecykling.dk/',
            settings,
            stageRaces,
        });

        expect(text).toContain('Forårstouren (etaper og samlet stilling) og 2 Klassikere');
        expect(text).toContain('Forårstouren: De bedste 4 af 5 etaper tæller til Tour-GC.');
        expect(text).toContain('Alle klassikere og alle etaper tæller til Sæsonstillingen.');
        expect(text).toContain('Mål: 1: 50, 2: 40, 3: 30');
        expect(text).not.toContain('5 bedste');
    });

    it('explains jerseys, point segments, badges and participation from the shared site texts', () => {
        const build = (classificationJerseys?: LlmsLeagueSettings['classificationJerseys']) => buildLlmsTxt({
            siteUrl: 'https://www.dansk-ecykling.dk',
            settings: { ...settings, classificationJerseys },
            stageRaces,
        });
        const text = build({ kom: { jerseyName: 'Basic 4' }, sprint: { jerseyName: 'Fluoro 1' } });

        expect(text).toContain(SEASON_JERSEY_INTRO);
        expect(text).toContain('- Bjergtrøje (Zwift-trøje: Basic 4): KOM-føreren');
        expect(text).toContain('- Spurttrøje (Zwift-trøje: Fluoro 1): Sprintføreren');
        expect(text).toContain('både spurter og stigninger (KOM)');
        expect(text).toContain('- 🐗 Frontsvin: Mest tid i front af en gruppe');
        expect(text).toContain('Zwift- og Strava-konto (begge er påkrævet)');
        expect(build()).not.toContain('- Bjergtrøje');
    });

    it('names a best-N season limit when one is configured', () => {
        const text = buildLlmsTxt({
            siteUrl: 'https://www.dansk-ecykling.dk',
            settings: { ...settings, seasonBestResultsCount: 3 },
            stageRaces,
        });

        expect(text).toContain('Sæsonstillingen bruger de 3 bedste sæsonpointlinjer.');
    });
});

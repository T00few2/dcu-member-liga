'use client';

import { Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useRegistration } from '@/hooks/useRegistration';
import { useAuth } from '@/lib/auth-context';
import { useLeagueSettingsQuery, useLeagueStandingsQuery, useRaceSummariesQuery, useStageRacesQuery } from '@/hooks/queries';
import RiderInfoForm from '@/components/register/RiderInfoForm';
import ConnectionsForm from '@/components/register/ConnectionsForm';
import AgreementsForm from '@/components/register/AgreementsForm';
import EmailVerificationStep from '@/components/register/EmailVerificationStep';
import CategoryTab from '@/components/register/CategoryTab';
import { latestClassificationRaceId } from '@/lib/classificationTiebreak';
import { wornSeasonJerseyForRider } from '@/lib/seasonJerseys';
import { seasonEvents, seasonModeEnabled, seasonRaces } from '@/lib/seasonUi';

type RegisterTab = 'info' | 'kategori' | 'connections' | 'agreements';
const REGISTER_TABS: RegisterTab[] = ['info', 'kategori', 'connections', 'agreements'];

function parseRegisterTab(value: string | null): RegisterTab {
    return REGISTER_TABS.includes((value || '') as RegisterTab) ? (value as RegisterTab) : 'info';
}

const MissingHints = ({ items }: { items: string[] }) => (
    <div className="mt-3 text-sm text-red-600 dark:text-red-400 space-y-1">
        <p className="font-medium">Mangler:</p>
        <ul className="list-disc list-inside space-y-0.5">
            {items.map((item, i) => <li key={i}>{item}</li>)}
        </ul>
    </div>
);

function LoginRequired({ linkPending, error }: { linkPending: boolean; error: string }) {
    const { signInWithGoogle, signInWithZwift } = useAuth();
    // 'register' always opens a clean /register, which would drop the waiting link.
    const intent = linkPending ? 'login' : 'register';
    return (
        <div className="max-w-md mx-auto mt-16 p-8 bg-card rounded-lg shadow-md border border-border text-center">
            <h1 className="text-2xl font-bold mb-3 text-card-foreground">
                {linkPending ? 'Log ind for at færdiggøre forbindelsen' : 'Log ind'}
            </h1>
            {error && <p className="text-red-600 dark:text-red-400 mb-4" role="alert">{error}</p>}
            <p className="text-muted-foreground mb-6">
                {linkPending
                    ? 'Du er ikke logget ind i denne browser. Log ind med den konto, du startede fra, så bliver forbindelsen gennemført.'
                    : 'Log ind for at tilmelde dig eller se din rytterprofil.'}
            </p>
            <div className="flex flex-col gap-3">
                <button
                    type="button"
                    onClick={() => signInWithZwift(intent)}
                    className="w-full bg-primary text-primary-foreground py-3 px-4 rounded-xl font-bold hover:bg-primary-dark"
                >
                    Log ind med Zwift
                </button>
                <button
                    type="button"
                    onClick={() => signInWithGoogle(intent)}
                    className="w-full border border-border py-3 px-4 rounded-xl font-bold hover:bg-secondary"
                >
                    Log ind med Google
                </button>
            </div>
        </div>
    );
}

function RegisterContent() {
    const router = useRouter();
    const pathname = usePathname();
    const {
        authLoading, fetchingProfile, needsLogin, linkPending, linkingProvider,
        name, setName,
        club, setClub, trainer, setTrainer, stravaConnected, zwiftConnected,
        acceptedCoC, setAcceptedCoC, acceptedDataPolicy, setAcceptedDataPolicy,
        acceptedPublicResults, setAcceptedPublicResults,
        clubs, loadingClubs, clubsError,
        trainers, loadingTrainers, trainersError,
        isRegistered, activeTab, setActiveTab, currentStep, setCurrentStep,
        submitting, savingProgress, message, error,
        clubValid,
        step0Valid, step1Valid, step2Valid, step3Valid,
        trainerRequiresDualRecording,
        step0MissingItems, step1MissingItems, step2MissingItems,
        handleConnectStrava, handleDisconnectStrava, handleConnectZwift, handleDisconnectZwift, handleRequestTrainer, saveData,
        discordUsername, handleConnectDiscord, handleDisconnectDiscord,
        clubKit, dropLevel,
        zwiftId,
        email, needsEmail, handleEmailVerified, canDisconnectZwift,
    } = useRegistration();
    const [changingEmail, setChangingEmail] = useState(false);

    const { data: leagueSettings } = useLeagueSettingsQuery();
    const standingsQuery = useLeagueStandingsQuery();
    const racesQuery = useRaceSummariesQuery();
    const stageRacesQuery = useStageRacesQuery();
    const seasonJersey = useMemo(() => {
        if (!zwiftId || !standingsQuery.data || racesQuery.isLoading || stageRacesQuery.isLoading) {
            return null;
        }
        const stageRaces = stageRacesQuery.data ?? [];
        return wornSeasonJerseyForRider(
            zwiftId,
            standingsQuery.data,
            // Special events never count toward the season classifications.
            latestClassificationRaceId(
                seasonRaces(racesQuery.data ?? []),
                new Set(seasonEvents(stageRaces).map((event) => event.id)),
                seasonModeEnabled(stageRaces, leagueSettings?.seasonRankPoints),
            ),
            leagueSettings?.classificationJerseys,
        );
    }, [
        zwiftId,
        standingsQuery.data,
        racesQuery.data,
        racesQuery.isLoading,
        stageRacesQuery.data,
        stageRacesQuery.isLoading,
        leagueSettings?.classificationJerseys,
        leagueSettings?.seasonRankPoints,
    ]);
    const verificationCategoryNames = useMemo(
        () =>
            (leagueSettings?.ligaCategories || [])
                .filter((c) => c.requiresVerification === true)
                .map((c) => c.name)
                .filter(Boolean),
        [leagueSettings?.ligaCategories],
    );

    useEffect(() => {
        if (typeof window === 'undefined' || !isRegistered) return;
        const syncFromUrl = () => {
            const params = new URLSearchParams(window.location.search);
            setActiveTab(parseRegisterTab(params.get('tab')));
        };
        syncFromUrl();
        window.addEventListener('popstate', syncFromUrl);
        return () => window.removeEventListener('popstate', syncFromUrl);
    }, [isRegistered, setActiveTab]);

    // The effect above sets the tab from the address, but this effect first runs with the
    // old tab in the same pass. Wait for that tab to arrive, or a link to ?tab=kategori
    // would be rewritten to ?tab=info.
    const urlTabSettled = useRef(false);
    useEffect(() => {
        if (typeof window === 'undefined' || !isRegistered) return;
        const params = new URLSearchParams(window.location.search);
        if (!urlTabSettled.current) {
            urlTabSettled.current = true;
            const urlTab = params.get('tab');
            if (urlTab && parseRegisterTab(urlTab) !== activeTab) return;
        }
        if (params.get('tab') === activeTab) return;
        params.set('tab', activeTab);
        const query = params.toString();
        router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    }, [activeTab, isRegistered, pathname, router]);

    if (needsLogin) return <LoginRequired linkPending={linkPending} error={error} />;

    if (authLoading || fetchingProfile) {
        return <div className="p-8 text-center text-muted-foreground">Indlæser profil...</div>;
    }

    const riderInfoProps = {
        name, setName, club, setClub, trainer, setTrainer,
        clubs, loadingClubs, clubsError,
        trainers, loadingTrainers, trainersError,
        onRequestTrainer: handleRequestTrainer,
        verificationCategoryNames,
        clubKit,
        dropLevel,
        seasonJersey,
    };

    const setRegisterTab = (nextTab: RegisterTab) => {
        setActiveTab(nextTab);
        if (typeof window === 'undefined' || !isRegistered) return;
        const params = new URLSearchParams(window.location.search);
        params.set('tab', nextTab);
        const query = params.toString();
        router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    };

    const TabButton = ({ id, label, active, warning = false }: { id: RegisterTab; label: string; active: boolean; warning?: boolean }) => (
        <button
            onClick={() => setRegisterTab(id)}
            className={`flex-none px-3 py-1.5 text-sm font-medium rounded whitespace-nowrap transition-colors ${
                active
                    ? 'bg-primary text-white shadow-sm'
                    : 'text-muted-foreground hover:text-foreground'
            } ${warning && !active ? 'text-orange-600 dark:text-orange-400' : ''}`}
        >
            {label} {warning && '⚠️'}
        </button>
    );

    // Which Next button is disabled
    const nextDisabled =
        currentStep === 0 ? !step0Valid :
        currentStep === 1 ? !step1Valid :
        !step2Valid;

    // Missing hints for the current step
    const currentMissingItems =
        currentStep === 0 ? step0MissingItems :
        currentStep === 1 ? step1MissingItems :
        currentStep === 2 ? step2MissingItems :
        [];

    return (
        <div className="max-w-2xl mx-auto mt-10 p-8 bg-card rounded-lg shadow-md border border-border">
            <div className="flex justify-between items-center mb-6">
                <h1 className="text-3xl font-bold text-card-foreground">
                    {isRegistered ? 'Rytterprofil' : 'Tilmelding'}
                </h1>
                {!isRegistered && (
                    <button
                        onClick={() => saveData(true)}
                        disabled={savingProgress}
                        className="text-sm text-muted-foreground hover:text-primary underline"
                    >
                        {savingProgress ? 'Gemmer...' : 'Gem kladde'}
                    </button>
                )}
            </div>

            {message && <div className="bg-green-50 text-green-700 p-4 rounded mb-6 border border-green-200">{message}</div>}
            {error && <div className="bg-red-50 text-red-700 p-4 rounded mb-6 border border-red-200">{error}</div>}

            {/* TABBED INTERFACE (Registered Users) */}
            {isRegistered && (
                <>
                    <div className="flex gap-1 mb-6 p-1 bg-muted rounded-lg overflow-x-auto scrollbar-hide">
                        <TabButton id="info" label="Rytterinfo" active={activeTab === 'info'} />
                        <TabButton id="kategori" label="Kategori" active={activeTab === 'kategori'} />
                        <TabButton id="connections" label="Forbindelser" active={activeTab === 'connections'} />
                        <TabButton id="agreements" label="Aftaler" active={activeTab === 'agreements'} />
                    </div>
                    <div className="min-h-[300px]">
                        {activeTab === 'info' && (
                            <div className="space-y-6">
                                {needsEmail ? (
                                    <EmailVerificationStep initialEmail={email} onVerified={handleEmailVerified} />
                                ) : changingEmail ? (
                                    <EmailVerificationStep
                                        title="Skift email"
                                        description="Indtast din nye email. Vi sender en kode, og den nye email gælder først, når du har bekræftet den."
                                        onVerified={(newEmail) => { handleEmailVerified(newEmail); setChangingEmail(false); }}
                                        onCancel={() => setChangingEmail(false)}
                                    />
                                ) : (
                                    <div className="rounded-lg border border-border p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2" data-testid="registered-email">
                                        <div className="min-w-0">
                                            <div className="text-sm text-muted-foreground">Registreret email</div>
                                            <div className="font-medium text-foreground break-all">{email || '–'}</div>
                                            <div className="text-xs text-muted-foreground">Bruges når vi kontakter dig om løb og ligaen.</div>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={() => setChangingEmail(true)}
                                            className="self-start sm:self-center px-4 py-2 border border-border rounded-lg text-sm font-medium hover:bg-secondary transition-colors"
                                        >
                                            Skift email
                                        </button>
                                    </div>
                                )}
                                <RiderInfoForm {...riderInfoProps} />
                            </div>
                        )}
                        {activeTab === 'connections' && (
                            <ConnectionsForm
                                stravaConnected={stravaConnected}
                                zwiftConnected={zwiftConnected}
                                linkingProvider={linkingProvider}
                                dualRecordingRequiresStrava={trainerRequiresDualRecording}
                                verificationCategoryNames={verificationCategoryNames}
                                handleConnectStrava={handleConnectStrava}
                                handleDisconnectStrava={handleDisconnectStrava}
                                handleConnectZwift={handleConnectZwift}
                                handleDisconnectZwift={handleDisconnectZwift}
                                canDisconnectZwift={canDisconnectZwift}
                                discordUsername={discordUsername}
                                handleConnectDiscord={handleConnectDiscord}
                                handleDisconnectDiscord={handleDisconnectDiscord}
                            />
                        )}
                        {activeTab === 'agreements' && (
                            <AgreementsForm
                                acceptedCoC={acceptedCoC} setAcceptedCoC={setAcceptedCoC}
                                acceptedDataPolicy={acceptedDataPolicy} setAcceptedDataPolicy={setAcceptedDataPolicy}
                                acceptedPublicResults={acceptedPublicResults} setAcceptedPublicResults={setAcceptedPublicResults}
                            />
                        )}
                        {activeTab === 'kategori' && <CategoryTab />}
                    </div>
                </>
            )}

            {/* STEPPER INTERFACE (New Users) — 4 steps: Info → Connections → Agreements → Review */}
            {!isRegistered && (
                <>
                    <div className="flex items-center justify-between mb-8 relative">
                        <div className="absolute left-0 top-1/2 -translate-y-1/2 w-full h-1 bg-secondary rounded-full -z-10" />
                        {[0, 1, 2, 3].map(step => (
                            <button
                                key={step}
                                type="button"
                                onClick={() => { if (step <= currentStep) setCurrentStep(step); }}
                                disabled={step > currentStep}
                                aria-label={`Gå til trin ${step + 1}`}
                                className={`w-8 h-8 rounded-full flex items-center justify-center font-bold text-sm bg-background border-2 transition-colors
                                    ${currentStep >= step ? 'border-primary text-primary' : 'border-muted text-muted-foreground'}
                                    ${step < currentStep ? 'cursor-pointer hover:bg-secondary/30' : 'cursor-default'}
                                `}
                            >
                                {step + 1}
                            </button>
                        ))}
                    </div>
                    <div className="min-h-[300px]">
                        {currentStep === 0 && (
                            <div className="animate-in fade-in slide-in-from-right-4 duration-300">
                                <h2 className="text-xl font-semibold mb-4 text-card-foreground">Rytterinformation</h2>
                                <div className="space-y-6">
                                    <RiderInfoForm {...riderInfoProps} />
                                    {needsEmail && <EmailVerificationStep initialEmail={email} onVerified={handleEmailVerified} />}
                                </div>
                            </div>
                        )}
                        {currentStep === 1 && (
                            <div className="animate-in fade-in slide-in-from-right-4 duration-300">
                                <h2 className="text-xl font-semibold mb-4 text-card-foreground">Forbind konti</h2>
                                <ConnectionsForm
                                    stravaConnected={stravaConnected}
                                    zwiftConnected={zwiftConnected}
                                    linkingProvider={linkingProvider}
                                    dualRecordingRequiresStrava={trainerRequiresDualRecording}
                                    verificationCategoryNames={verificationCategoryNames}
                                    handleConnectStrava={handleConnectStrava}
                                    handleDisconnectStrava={handleDisconnectStrava}
                                    handleConnectZwift={handleConnectZwift}
                                    handleDisconnectZwift={handleDisconnectZwift}
                                canDisconnectZwift={canDisconnectZwift}
                                    discordUsername={discordUsername}
                                    handleConnectDiscord={handleConnectDiscord}
                                    handleDisconnectDiscord={handleDisconnectDiscord}
                                />
                            </div>
                        )}
                        {currentStep === 2 && (
                            <div className="animate-in fade-in slide-in-from-right-4 duration-300">
                                <h2 className="text-xl font-semibold mb-4 text-card-foreground">Aftaler</h2>
                                <AgreementsForm
                                    acceptedCoC={acceptedCoC} setAcceptedCoC={setAcceptedCoC}
                                    acceptedDataPolicy={acceptedDataPolicy} setAcceptedDataPolicy={setAcceptedDataPolicy}
                                    acceptedPublicResults={acceptedPublicResults} setAcceptedPublicResults={setAcceptedPublicResults}
                                />
                            </div>
                        )}
                        {currentStep === 3 && (
                            <div className="animate-in fade-in slide-in-from-right-4 duration-300">
                                <h2 className="text-xl font-semibold mb-4 text-card-foreground">Bekræft tilmelding</h2>
                                <p className="text-sm text-muted-foreground mb-4">
                                    Gennemse dine oplysninger nedenfor. Tryk &ldquo;Tilbage&rdquo; for at rette noget.
                                </p>
                                <div className="rounded-lg border border-border divide-y divide-border text-sm">
                                    <div className="flex justify-between px-4 py-3">
                                        <span className="text-muted-foreground">Navn</span>
                                        <span className="font-medium text-foreground">{name}</span>
                                    </div>
                                    {email && (
                                        <div className="flex justify-between px-4 py-3 gap-4">
                                            <span className="text-muted-foreground">Email</span>
                                            <span className="font-medium text-foreground break-all">{email}</span>
                                        </div>
                                    )}
                                    <div className="flex justify-between px-4 py-3">
                                        <span className="text-muted-foreground">Klub</span>
                                        <span className="font-medium text-foreground">{club}</span>
                                    </div>
                                    <div className="flex justify-between px-4 py-3">
                                        <span className="text-muted-foreground">Hometrainer / Wattmåler</span>
                                        <span className="font-medium text-foreground">{trainer}</span>
                                    </div>
                                    <div className="flex justify-between px-4 py-3">
                                        <span className="text-muted-foreground">Zwift</span>
                                        <span className="font-medium text-green-600 dark:text-green-400">Forbundet ✓</span>
                                    </div>
                                    {trainerRequiresDualRecording && (
                                        <div className="flex justify-between px-4 py-3">
                                            <span className="text-muted-foreground">Strava (dual recording)</span>
                                            <span className="font-medium text-green-600 dark:text-green-400">Forbundet ✓</span>
                                        </div>
                                    )}
                                    <div className="flex justify-between px-4 py-3">
                                        <span className="text-muted-foreground">Aftaler</span>
                                        <span className="font-medium text-green-600 dark:text-green-400">Alle accepteret ✓</span>
                                    </div>
                                </div>
                            </div>
                        )}
                    </div>
                </>
            )}

            {/* Footer Buttons */}
            <div className="mt-8 pt-6 border-t border-border flex justify-end gap-3">
                {isRegistered ? (
                    <button
                        onClick={() => saveData(false)}
                        disabled={submitting || !clubValid || (trainerRequiresDualRecording && !stravaConnected)}
                        className="px-6 py-2 bg-primary text-primary-foreground font-bold rounded-lg hover:bg-primary-dark disabled:opacity-50"
                    >
                        {submitting ? 'Gemmer...' : 'Gem ændringer'}
                    </button>
                ) : (
                    <>
                        {currentStep > 0 && (
                            <button
                                onClick={() => setCurrentStep(prev => prev - 1)}
                                className="px-6 py-2 border border-border rounded-lg hover:bg-secondary transition-colors"
                            >
                                Tilbage
                            </button>
                        )}
                        {currentStep < 3 ? (
                            <button
                                onClick={() => setCurrentStep(prev => prev + 1)}
                                disabled={nextDisabled}
                                className="px-6 py-2 bg-primary text-primary-foreground font-bold rounded-lg hover:bg-primary-dark disabled:opacity-50"
                            >
                                Næste
                            </button>
                        ) : (
                            <button
                                onClick={() => saveData(false)}
                                disabled={submitting || !step3Valid}
                                className="px-8 py-2 bg-green-600 text-white font-bold rounded-lg hover:bg-green-700 disabled:opacity-50"
                            >
                                {submitting ? 'Tilmelder...' : 'Gennemfør tilmelding'}
                            </button>
                        )}
                    </>
                )}
            </div>

            {/* Hints */}
            {isRegistered && !clubValid && !loadingClubs && (
                <p className="mt-3 text-sm text-red-600 dark:text-red-400">
                    Du skal vælge din DCU-klub fra listen for at gemme ændringer.
                </p>
            )}
            {isRegistered && trainerRequiresDualRecording && !stravaConnected && (
                <p className="mt-3 text-sm text-yellow-700 dark:text-yellow-300">
                    Strava-forbindelse er påkrævet for den valgte hometrainer (dual recording).
                </p>
            )}
            {!isRegistered && currentStep < 3 && currentMissingItems.length > 0 && nextDisabled && (
                <MissingHints items={currentMissingItems} />
            )}
        </div>
    );
}

export default function RegisterPage() {
    return (
        <Suspense fallback={<div className="p-8 text-center text-muted-foreground">Indlæser...</div>}>
            <RegisterContent />
        </Suspense>
    );
}

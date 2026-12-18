'use client';

import { useState, useEffect, useRef } from 'react';
import { useSearchParams, useRouter } from 'next/navigation';
import { useAuth } from '@/lib/auth-context';
import { useToast } from '@/components/ToastProvider';

import { API_URL } from '@/lib/api';
import type { ClubKitPayload } from '@/lib/clubKitCopy';
import { savePendingLink } from '@/lib/pendingLink';
import { loadProfile } from '@/lib/profileFetch';
import { useQueryClient } from '@tanstack/react-query';

function linkError(label: string, status?: string): string {
    if (status === 'cancelled') return `${label}-forbindelsen blev afbrudt.`;
    if (status === 'expired') return `${label}-login udløb. Prøv igen.`;
    if (status === 'mismatch') return `${label}-forbindelsen blev startet af en anden konto. Start den igen her.`;
    return `${label}-forbindelsen mislykkedes. Prøv igen.`;
}

async function isConnected(token: string, provider: 'zwift' | 'strava'): Promise<boolean> {
    const res = await fetch(`${API_URL}/profile`, { headers: { 'Authorization': `Bearer ${token}` } });
    const profile = res.ok ? await res.json() : {};
    return !!(provider === 'zwift' ? profile.zwiftConnected : profile.stravaConnected);
}

export function useRegistration() {
    const { user, loading: authLoading, refreshProfile, isZwiftOnlyLogin } = useAuth();
    const { showToast } = useToast();
    const queryClient = useQueryClient();
    const router = useRouter();
    const searchParams = useSearchParams();
    const stravaStatusParam = searchParams.get('strava');
    const zwiftStatusParam = searchParams.get('zwift');
    const discordStatusParam = searchParams.get('discord');
    const oauthStateParam = searchParams.get('state');
    const discordTokenParam = searchParams.get('token');
    const discordConfirmed = useRef(false);
    const codeParam = searchParams.get('code');
    const oauthConfirmed = useRef(false);
    const oauthProvider = zwiftStatusParam === 'confirm' ? 'zwift' : stravaStatusParam === 'confirm' ? 'strava' : null;
    // Set while a Zwift / Strava link is being finished, so the connect buttons wait for it.
    const [linkingProvider, setLinkingProvider] = useState<'zwift' | 'strava' | null>(
        oauthStateParam && codeParam ? oauthProvider : null,
    );
    // The link's own messages matter more than "draft loaded" on the way back from a login.
    const returnedFromLink = useRef(!!(stravaStatusParam || zwiftStatusParam || discordStatusParam));

    // User Data
    const [name, setName] = useState('');
    const [zwiftId, setZwiftId] = useState('');
    const [club, setClub] = useState('');
    const [trainer, setTrainer] = useState('');
    const [stravaConnected, setStravaConnected] = useState(false);
    const [zwiftConnected, setZwiftConnected] = useState(false);
    // Linked Discord username (null when not linked); used by the help-channel bot.
    const [discordUsername, setDiscordUsername] = useState<string | null>(null);
    // Contact email. Google riders get it from their login; Zwift sign-in riders
    // confirm one by code (Zwift does not share an email).
    const [email, setEmail] = useState('');
    const [emailVerified, setEmailVerified] = useState(false);
    const [acceptedCoC, setAcceptedCoC] = useState(false);
    const [acceptedDataPolicy, setAcceptedDataPolicy] = useState(false);
    const [acceptedPublicResults, setAcceptedPublicResults] = useState(false);

    // Verification Data
    const [weightVerificationStatus, setWeightVerificationStatus] = useState<'none' | 'pending' | 'submitted' | 'approved' | 'rejected'>('none');
    const [weightVerificationVideoLink, setWeightVerificationVideoLink] = useState('');
    const [weightVerificationDeadline, setWeightVerificationDeadline] = useState<{ seconds: number; nanoseconds: number } | string | null>(null);
    const [verificationRequests, setVerificationRequests] = useState<{
        requestId: string;
        status: 'pending' | 'submitted' | 'approved' | 'rejected';
        requestedAt?: { seconds: number } | string | null;
        submittedAt?: { seconds: number } | string | null;
        videoLink?: string;
        rejectionReason?: string;
        deadline?: { seconds: number } | string | null;
        weighInDate?: string;
        source?: string;
    }[]>([]);
    const [dualRecordingOptIn, setDualRecordingOptIn] = useState(false);
    const [dualRecordingMethod, setDualRecordingMethod] = useState<'direct' | 'strava' | 'upload'>('strava');
    const [ligaCategory, setLigaCategory] = useState<string | null>(null);
    const [clubKit, setClubKit] = useState<ClubKitPayload | null>(null);
    const [dropLevel, setDropLevel] = useState<number | null>(null);

    // Policy Versions
    const [requiredDataPolicyVersion, setRequiredDataPolicyVersion] = useState<string | null>(null);
    const [requiredPublicResultsConsentVersion, setRequiredPublicResultsConsentVersion] = useState<string | null>(null);

    // Lists & Loading
    const [clubs, setClubs] = useState<{ name: string; district: string; type: string }[]>([]);
    const [loadingClubs, setLoadingClubs] = useState(true);
    const [clubsError, setClubsError] = useState('');
    const [trainers, setTrainers] = useState<{ id: string; name: string; status: string; dualRecordingRequired: boolean }[]>([]);
    const [loadingTrainers, setLoadingTrainers] = useState(true);
    const [trainersError, setTrainersError] = useState('');

    // Helper State
    const [initialData, setInitialData] = useState<{ zwiftId?: string }>({});

    // UI State
    const [isRegistered, setIsRegistered] = useState(false);
    const [fetchingProfile, setFetchingProfile] = useState(true);
    const [activeTab, setActiveTab] = useState('info');
    const [currentStep, setCurrentStep] = useState(0);
    const [submitting, setSubmitting] = useState(false);
    const [savingProgress, setSavingProgress] = useState(false);
    const [message, setMessage] = useState('');
    const [error, setError] = useState('');
    const [profileTick, setProfileTick] = useState(0);

    // --- Effects ---

    useEffect(() => {
        fetch(`${API_URL}/clubs`)
            .then(res => res.json())
            .then(d => { setClubs(d.clubs || []); setLoadingClubs(false); })
            .catch(() => { setClubsError('Kunne ikke hente klubber. Genindlæs siden.'); setLoadingClubs(false); });
        fetch(`${API_URL}/trainers`)
            .then(res => res.json())
            .then(d => { setTrainers(d.trainers || []); setLoadingTrainers(false); })
            .catch(() => { setTrainersError('Kunne ikke hente hometrainere. Genindlæs siden.'); setLoadingTrainers(false); });
    }, []);

    // Keep in-progress rider info locally so OAuth redirects and reloads do not wipe input.
    // Skip the first run: it would overwrite the saved draft with the empty initial state
    // before the return-from-OAuth effects below restore it.
    const persistReady = useRef(false);
    useEffect(() => {
        if (typeof window === 'undefined') return;
        if (!persistReady.current) {
            persistReady.current = true;
            return;
        }
        localStorage.setItem('temp_reg_name', name || '');
        localStorage.setItem('temp_reg_club', club || '');
        localStorage.setItem('temp_reg_trainer', trainer || '');
    }, [name, club, trainer]);

    useEffect(() => {
        const fetchProfile = async () => {
            if (!user) return;
            try {
                // Sign-in has just read the profile: reuse that answer instead of a second
                // round trip. After a link (profileTick > 0) ask the server again.
                // eslint-disable-next-line @typescript-eslint/no-explicit-any
                const data = await loadProfile<any>(queryClient, user, profileTick > 0 ? 0 : 60_000);
                if (data) {
                    setRequiredDataPolicyVersion(data.requiredDataPolicyVersion || null);
                    setRequiredPublicResultsConsentVersion(data.requiredPublicResultsConsentVersion || null);
                    setEmail(data.email || '');
                    setEmailVerified(!!data.emailVerified);

                    if (data.registered || data.hasDraft || data.zwiftConnected || data.zwiftId) {
                        const tempName = typeof window !== 'undefined' ? (localStorage.getItem('temp_reg_name') || '').trim() : '';
                        const backendName = (data.name || '').trim();
                        setName(prev => {
                            if (backendName) return backendName;
                            if ((prev || '').trim()) return prev;
                            if (tempName) return tempName;
                            return user.displayName || '';
                        });
                        setZwiftId(data.zwiftId || '');
                        // Keep what the rider typed before connecting when the server has none yet.
                        setClub(prev => data.club || prev);
                        setTrainer(prev => data.trainer || prev);
                        setStravaConnected(data.stravaConnected || false);
                        setZwiftConnected(data.zwiftConnected || false);
                        setDiscordUsername(data.discordUsername ?? null);
                        setAcceptedCoC(data.acceptedCoC || false);
                        setAcceptedDataPolicy(!!data.acceptedDataPolicy && data.dataPolicyVersion === data.requiredDataPolicyVersion);
                        setAcceptedPublicResults(!!data.acceptedPublicResults && data.publicResultsConsentVersion === data.requiredPublicResultsConsentVersion);
                        setWeightVerificationStatus(data.weightVerificationStatus || 'none');
                        setWeightVerificationVideoLink(data.weightVerificationVideoLink || '');
                        setWeightVerificationDeadline(data.weightVerificationDeadline || null);
                        setVerificationRequests(data.verificationRequests || []);
                        setDualRecordingOptIn(!!data.dualRecordingOptIn);
                        setDualRecordingMethod(
                            data.dualRecordingMethod === 'direct' || data.dualRecordingMethod === 'upload'
                                ? data.dualRecordingMethod
                                : 'strava',
                        );
                        setLigaCategory(data.ligaCategory?.category || null);
                        setClubKit(data.clubKit || null);
                        setDropLevel(typeof data.dropLevel === 'number' ? data.dropLevel : null);
                        setInitialData({ zwiftId: data.zwiftId });
                        setIsRegistered(data.registered);
                        if (data.hasDraft && !data.registered && !returnedFromLink.current) setMessage('Velkommen tilbage! Kladde indlæst.');
                    } else if (user.displayName) {
                        setName(user.displayName);
                    }
                }
            } catch (e) {
                console.error(e);
            } finally {
                setFetchingProfile(false);
            }
        };
        if (user && !authLoading) fetchProfile();
    }, [user, authLoading, profileTick, queryClient]);

    useEffect(() => {
        if (stravaStatusParam === 'connected') {
            setStravaConnected(true);
            setMessage('Strava forbundet med succes!');
            setActiveTab('connections');
            setCurrentStep(1);
            const tempName = localStorage.getItem('temp_reg_name');
            if (tempName) {
                setName(tempName);
                setClub(localStorage.getItem('temp_reg_club') || '');
                setTrainer(localStorage.getItem('temp_reg_trainer') || '');
            }
        }
    }, [stravaStatusParam]);

    useEffect(() => {
        if (zwiftStatusParam === 'connected') {
            setZwiftConnected(true);
            setMessage('Zwift forbundet med succes!');
            setActiveTab('connections');
            setCurrentStep(1);
            const tempName = localStorage.getItem('temp_reg_name');
            if (tempName) {
                setName(tempName);
                setClub(localStorage.getItem('temp_reg_club') || '');
                setTrainer(localStorage.getItem('temp_reg_trainer') || '');
            }
        }
    }, [zwiftStatusParam]);

    // Back from Strava / Zwift: the link is only made when this logged-in rider confirms it.
    const returnedFromZwiftOrStrava = !!oauthProvider || [zwiftStatusParam, stravaStatusParam].some(s => s === 'cancelled' || s === 'expired' || s === 'error');
    useEffect(() => {
        if (!returnedFromZwiftOrStrava) return;
        setActiveTab('connections');
        setCurrentStep(1);
        const tempName = localStorage.getItem('temp_reg_name');
        if (tempName) {
            setName(tempName);
            setClub(localStorage.getItem('temp_reg_club') || '');
            setTrainer(localStorage.getItem('temp_reg_trainer') || '');
        }
        for (const [status, label] of [[zwiftStatusParam, 'Zwift'], [stravaStatusParam, 'Strava']] as const) {
            if (status === 'cancelled' || status === 'expired' || status === 'error') setError(linkError(label, status));
        }
    }, [returnedFromZwiftOrStrava, zwiftStatusParam, stravaStatusParam]);

    // Not logged in here (e.g. the login app returned to another browser): remember the link, so
    // it is finished after the rider logs in.
    useEffect(() => {
        if (authLoading || user) return;
        if ([zwiftStatusParam, stravaStatusParam, discordStatusParam].includes('confirm')) {
            savePendingLink(`/register?${searchParams.toString()}`);
        }
    }, [authLoading, user, zwiftStatusParam, stravaStatusParam, discordStatusParam, searchParams]);

    useEffect(() => {
        if (!oauthProvider || !oauthStateParam || !codeParam || !user || oauthConfirmed.current) return;
        oauthConfirmed.current = true;
        const label = oauthProvider === 'zwift' ? 'Zwift' : 'Strava';
        (async () => {
            try {
                setMessage(`Forbinder ${label}...`);
                const token = await user.getIdToken();
                const res = await fetch(`${API_URL}/${oauthProvider}/confirm`, {
                    method: 'POST',
                    headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                    body: JSON.stringify({ state: oauthStateParam, code: codeParam }),
                });
                const data = await res.json().catch(() => ({}));
                // "expired" also comes back when an earlier confirm got through but its answer was lost.
                const connected = data.status === 'connected'
                    || (data.status === 'expired' && await isConnected(token, oauthProvider));
                if (connected) {
                    if (oauthProvider === 'zwift') setZwiftConnected(true); else setStravaConnected(true);
                    setMessage(`${label} forbundet med succes!`);
                    setProfileTick((tick) => tick + 1); // a profile read that raced the link sees it now
                } else {
                    setMessage('');
                    setError(linkError(label, data.status));
                }
                // The code is spent: drop it from the URL so a refresh does nothing.
                router.replace('/register', { scroll: false });
            } catch {
                // The request never reached the server: keep the URL so a refresh retries.
                oauthConfirmed.current = false;
                setMessage('');
                setError(`${label}-forbindelsen kunne ikke gennemføres. Genindlæs siden for at prøve igen.`);
            } finally {
                setLinkingProvider(null);
            }
        })();
    }, [oauthProvider, oauthStateParam, codeParam, user, router]);

    useEffect(() => {
        if (!discordStatusParam) return;
        // Back from Discord: same step and in-progress fields as after Strava / Zwift.
        setActiveTab('connections');
        setCurrentStep(1);
        const tempName = localStorage.getItem('temp_reg_name');
        if (tempName) {
            setName(tempName);
            setClub(localStorage.getItem('temp_reg_club') || '');
            setTrainer(localStorage.getItem('temp_reg_trainer') || '');
        }
        showDiscordStatus(discordStatusParam);
    }, [discordStatusParam]);

    // Back from Discord: the link is only made when this logged-in rider confirms it.
    useEffect(() => {
        if (discordStatusParam !== 'confirm' || !oauthStateParam || !user || discordConfirmed.current) return;
        discordConfirmed.current = true;
        (async () => {
            try {
                const token = await user.getIdToken();
                const res = await fetch(`${API_URL}/discord/confirm`, {
                    method: 'POST',
                    headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                    body: JSON.stringify({ state: oauthStateParam, token: discordTokenParam }),
                });
                const data = await res.json().catch(() => ({}));
                if (data.status === 'connected') {
                    setDiscordUsername(data.username || null);
                    setProfileTick((tick) => tick + 1); // a profile read that raced the link sees it now
                }
                showDiscordStatus(data.status || 'error');
                // The server answered, so the state is spent: drop it (and the token) from the
                // URL so a refresh does nothing.
                router.replace('/register', { scroll: false });
            } catch {
                // The request never reached the server (network / auth glitch): the state is
                // still valid, so keep the URL and allow a retry (e.g. a refresh).
                discordConfirmed.current = false;
                setError('Discord-forbindelsen kunne ikke gennemføres. Genindlæs siden for at prøve igen.');
            }
        })();
    }, [discordStatusParam, oauthStateParam, discordTokenParam, user, router]);

    function showDiscordStatus(status: string) {
        if (status === 'confirm') return; // the confirm effect reports the outcome
        if (status === 'connected') setMessage('Discord forbundet!');
        else if (status === 'taken') setError('Den Discord-konto er allerede forbundet til en anden rytter.');
        else if (status === 'cancelled') setError('Discord-forbindelsen blev afbrudt.');
        else if (status === 'expired') setError('Discord-login udløb. Prøv igen.');
        else if (status === 'mismatch') setError('Discord-forbindelsen blev startet af en anden konto. Start den igen her.');
        else setError('Discord-forbindelsen mislykkedes. Prøv igen.');
    }

    // --- Actions ---

    const handleConnectDiscord = async () => {
        localStorage.setItem('temp_reg_name', name);
        localStorage.setItem('temp_reg_club', club);
        localStorage.setItem('temp_reg_trainer', trainer);
        try {
            const token = await user?.getIdToken();
            const res = await fetch(`${API_URL}/discord/login`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            });
            const data = await res.json();
            if (data.url) window.location.href = data.url;
            else throw new Error(data.message || 'Kunne ikke starte Discord-forbindelsen');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleDisconnectDiscord = async () => {
        try {
            const token = await user?.getIdToken();
            const res = await fetch(`${API_URL}/discord/unlink`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}` },
            });
            if (!res.ok) throw new Error('Kunne ikke frakoble Discord');
            setDiscordUsername(null);
            showToast('Discord frakoblet', 'success');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleConnectStrava = async () => {
        localStorage.setItem('temp_reg_name', name);
        localStorage.setItem('temp_reg_club', club);
        localStorage.setItem('temp_reg_trainer', trainer);
        try {
            const token = await user?.getIdToken();
            const res = await fetch(`${API_URL}/strava/login`, {
                method: 'POST',
                body: JSON.stringify({}),
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
            });
            const data = await res.json();
            if (data.url) window.location.href = data.url;
            else throw new Error(data.message);
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleConnectZwift = async () => {
        localStorage.setItem('temp_reg_name', name);
        localStorage.setItem('temp_reg_club', club);
        localStorage.setItem('temp_reg_trainer', trainer);
        try {
            const token = await user?.getIdToken();
            const res = await fetch(`${API_URL}/zwift/login`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ promptLogin: true }),
            });
            const data = await res.json();
            if (data.url) window.location.href = data.url;
            else throw new Error(data.message || 'Failed to start Zwift OAuth');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleDisconnectZwift = async () => {
        try {
            const token = await user?.getIdToken();
            const res = await fetch(`${API_URL}/zwift/deauthorize`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}` },
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                throw new Error(data.message || 'Kunne ikke afbryde Zwift');
            }
            setZwiftConnected(false);
            setZwiftId('');
            showToast('Zwift disconnected', 'success');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleDisconnectStrava = async () => {
        try {
            const token = await user?.getIdToken();
            await fetch(`${API_URL}/strava/deauthorize`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}` },
            });
            setStravaConnected(false);
            showToast('Strava disconnected', 'success');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const handleRequestTrainer = async (tName: string) => {
        try {
            const token = await user?.getIdToken();
            await fetch(`${API_URL}/trainers/request`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({ trainerName: tName, requesterName: name }),
            });
            setMessage('Trainer requested!');
        } catch (e: any) {
            setError(e.message);
        }
    };

    const saveData = async (isDraft: boolean) => {
        if (!user) return;
        if (!isDraft) setSubmitting(true); else setSavingProgress(true);
        setError('');
        setMessage('');
        try {
            const token = await user.getIdToken();
            const res = await fetch(`${API_URL}/signup`, {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name, club, trainer,
                    acceptedCoC, acceptedDataPolicy, acceptedPublicResults,
                    dataPolicyVersion: requiredDataPolicyVersion,
                    publicResultsConsentVersion: requiredPublicResultsConsentVersion,
                    uid: user.uid,
                    draft: isDraft,
                }),
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.message);
            setInitialData({ zwiftId });
            setMessage(isDraft ? 'Kladde gemt.' : 'Profil opdateret!');
            showToast(isDraft ? 'Kladde gemt' : 'Gemt!', 'success');
            if (!isDraft) {
                localStorage.removeItem('temp_reg_name');
                localStorage.removeItem('temp_reg_club');
                localStorage.removeItem('temp_reg_trainer');
                setIsRegistered(true);
                await refreshProfile();
                router.push('/');
            }
        } catch (e: any) {
            setError(e.message);
        } finally {
            setSubmitting(false);
            setSavingProgress(false);
        }
    };

    // Validation
    const selectedTrainer = trainers.find(t => t.name === trainer);
    const trainerRequiresDualRecording = !!selectedTrainer?.dualRecordingRequired;
    // Club is only valid when it matches an entry in the loaded list.
    // While clubs are still loading we treat a non-empty value as tentatively valid
    // so that drafts loaded from the server don't flash a false error.
    const clubValid = loadingClubs ? !!club : clubs.some(c => c.name === club);
    const needsEmail = !user?.email && !emailVerified;
    const step0Valid = !!name && clubValid && !!trainer && !needsEmail;
    const step1Valid = !!zwiftConnected && !!stravaConnected;
    const step2Valid = acceptedCoC && acceptedDataPolicy && acceptedPublicResults;
    const step3Valid = step0Valid && step1Valid && step2Valid;

    const step0MissingItems = [
        ...(!name ? ['Angiv dit fulde navn'] : []),
        ...(!clubValid ? ['Vælg din DCU-klub fra listen'] : []),
        ...(!trainer ? ['Vælg hometrainer/wattmåler'] : []),
        ...(needsEmail ? ['Bekræft din email'] : []),
    ];
    const step1MissingItems = [
        ...(!zwiftConnected ? ['Forbind din Zwift-konto'] : []),
        ...(!stravaConnected ? ['Forbind din Strava-konto'] : []),
    ];
    const step2MissingItems = [
        ...(!acceptedCoC ? ['Accepter adfærdskodekset'] : []),
        ...(!acceptedDataPolicy ? ['Accepter datapolitikken'] : []),
        ...(!acceptedPublicResults ? ['Accepter offentliggørelse af navn og resultater'] : []),
    ];

    return {
        // Auth
        authLoading,
        needsLogin: !authLoading && !user,
        linkPending: [zwiftStatusParam, stravaStatusParam, discordStatusParam].includes('confirm'),
        linkingProvider,
        fetchingProfile,
        // User Data
        name, setName,
        zwiftId, setZwiftId,
        club, setClub,
        trainer, setTrainer,
        stravaConnected,
        zwiftConnected,
        // Email on the profile (confirmed by code), else the Google login email.
        email: email || user?.email || '',
        needsEmail,
        handleEmailVerified: (verifiedEmail: string) => {
            setEmail(verifiedEmail);
            setEmailVerified(true);
            setMessage('Email bekræftet.');
        },
        canDisconnectZwift: !isZwiftOnlyLogin,
        acceptedCoC, setAcceptedCoC,
        acceptedDataPolicy, setAcceptedDataPolicy,
        acceptedPublicResults, setAcceptedPublicResults,
        // Verification
        weightVerificationStatus,
        weightVerificationVideoLink,
        weightVerificationDeadline,
        verificationRequests,
        dualRecordingOptIn,
        dualRecordingMethod,
        ligaCategory,
        clubKit,
        dropLevel,
        refreshProfile: async () => {
            await refreshProfile();
            setProfileTick((tick) => tick + 1);
        },
        // Lists
        clubs, loadingClubs, clubsError,
        trainers, loadingTrainers, trainersError,
        // UI
        isRegistered,
        activeTab, setActiveTab,
        currentStep, setCurrentStep,
        submitting, savingProgress,
        message, error,
        // Validation
        clubValid,
        step0Valid, step1Valid, step2Valid, step3Valid,
        trainerRequiresDualRecording,
        step0MissingItems, step1MissingItems, step2MissingItems,
        // Actions
        handleConnectStrava,
        handleDisconnectStrava,
        discordUsername,
        handleConnectDiscord,
        handleDisconnectDiscord,
        handleConnectZwift,
        handleDisconnectZwift,
        handleRequestTrainer,
        saveData,
    };
}

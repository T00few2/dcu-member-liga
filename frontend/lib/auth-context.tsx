'use client';

import { createContext, useContext, useEffect, useState, useCallback } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  User,
  onAuthStateChanged,
  signInWithPopup,
  signInWithCustomToken,
  GoogleAuthProvider,
  signOut as firebaseSignOut
} from 'firebase/auth';
import { auth } from './firebase';
import { isInAppBrowser } from './browser-detection';
import { useToast } from '@/components/ToastProvider';
import { usePathname, useRouter } from 'next/navigation';
import { API_URL } from './api';

/** A rider's division in one vELO2 special event (from GET /profile). */
export interface SpecialDivisionInfo {
  eventId: string;
  eventName: string;
  /** False while the admin is still grouping divisions: show "TBD". */
  confirmed: boolean;
  /** True once the event's first race has started: no more changes. */
  locked: boolean;
  baseDivision: string | null;
  division: string | null;
  chosenDivision: string | null;
  /** Divisions the rider may pick: their own and every higher one, top first. */
  options: string[];
}

interface AuthContextType {
  user: User | null;
  userCategory: string | null;
  /** Rider's vELO2 category on ZwiftRacing.app (e.g. "Sapphire"); null without a rating. */
  userVelo2Category: string | null;
  /** Per open vELO2 special event (by event id): the rider's division and choices. */
  specialDivisions: Record<string, SpecialDivisionInfo>;
  loading: boolean;
  /** True once Firebase has said whether someone is signed in (before profile/claims load). */
  authReady: boolean;
  isRegistered: boolean;
  isAdmin: boolean;
  needsConsentUpdate: boolean;
  hasSeenWelcomeModal: boolean;
  requiredDataPolicyVersion: string | null;
  requiredPublicResultsConsentVersion: string | null;
  authIntent: 'login' | 'register' | null;
  clearAuthIntent: () => void;
  signInWithGoogle: (intent?: 'login' | 'register') => void;
  signInWithZwift: (intent?: 'login' | 'register') => Promise<void>;
  completeZwiftSignIn: (customToken: string, intent?: 'login' | 'register' | null) => Promise<void>;
  /** True when the user can only log in with Zwift (no Google or other provider linked). */
  isZwiftOnlyLogin: boolean;
  logOut: () => Promise<void>;
  refreshProfile: () => Promise<void>;
  refreshClaims: () => Promise<void>;
  profileLoaded: boolean;
  isImpersonating: boolean;
  toggleImpersonation: () => void;
  weightVerificationStatus: 'none' | 'pending' | 'submitted' | 'approved' | 'rejected';
  requestNotificationPermission: () => Promise<boolean>;
}

const AuthContext = createContext<AuthContextType>({
  user: null,
  userCategory: null,
  userVelo2Category: null,
  specialDivisions: {},
  loading: true,
  authReady: false,
  isRegistered: false,
  isAdmin: false,
  needsConsentUpdate: false,
  hasSeenWelcomeModal: false,
  requiredDataPolicyVersion: null,
  requiredPublicResultsConsentVersion: null,
  authIntent: null,
  clearAuthIntent: () => { },
  signInWithGoogle: async () => { },
  signInWithZwift: async () => { },
  completeZwiftSignIn: async () => { },
  isZwiftOnlyLogin: false,
  logOut: async () => { },
  refreshProfile: async () => { },
  refreshClaims: async () => { },
  profileLoaded: false,
  isImpersonating: false,
  toggleImpersonation: () => { },
  weightVerificationStatus: 'none',
  requestNotificationPermission: async () => false,
});

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [userCategory, setUserCategory] = useState<string | null>(null);
  const [userVelo2Category, setUserVelo2Category] = useState<string | null>(null);
  const [specialDivisions, setSpecialDivisions] = useState<Record<string, SpecialDivisionInfo>>({});
  const [loading, setLoading] = useState(true);
  const [authReady, setAuthReady] = useState(false);
  const [isRegistered, setIsRegistered] = useState(false);
  const [realIsAdmin, setRealIsAdmin] = useState(false);
  const [isImpersonating, setIsImpersonating] = useState(false);
  const isAdmin = realIsAdmin && !isImpersonating;
  const [needsConsentUpdate, setNeedsConsentUpdate] = useState(false);
  const [hasSeenWelcomeModal, setHasSeenWelcomeModal] = useState(false);
  const [requiredDataPolicyVersion, setRequiredDataPolicyVersion] = useState<string | null>(null);
  const [requiredPublicResultsConsentVersion, setRequiredPublicResultsConsentVersion] = useState<string | null>(null);
  const [weightVerificationStatus, setWeightVerificationStatus] = useState<'none' | 'pending' | 'submitted' | 'approved' | 'rejected'>('none');
  const [authIntent, setAuthIntent] = useState<'login' | 'register' | null>(null);
  const [profileLoaded, setProfileLoaded] = useState(false);
  const router = useRouter();
  const pathname = usePathname();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  // Data that belongs to the signed-in rider. Cleared on sign-out so the next
  // person on this browser never sees it (pages no longer wait for /profile).
  const clearUserScopedQueries = useCallback(() => {
    queryClient.removeQueries({ queryKey: ['profile'] });
    queryClient.removeQueries({ queryKey: ['participants'] });
  }, [queryClient]);

  const fetchProfile = useCallback(async (currentUser: User) => {
    try {
      const idToken = await currentUser.getIdToken();
      const res = await fetch(`${API_URL}/profile`, {
        headers: {
          'Authorization': `Bearer ${idToken}`
        }
      });
      if (res.ok) {
        const data = await res.json();
        // Same payload as useProfileQuery: seed it so pages skip a second /profile call.
        queryClient.setQueryData(['profile', currentUser.uid], data);
        setIsRegistered(!!data.registered);
        setHasSeenWelcomeModal(!!data.welcomeSeen);
        setWeightVerificationStatus(data.weightVerificationStatus || 'none');
        const requiredPolicy = data.requiredDataPolicyVersion;
        const requiredPublic = data.requiredPublicResultsConsentVersion;
        setRequiredDataPolicyVersion(requiredPolicy || null);
        setRequiredPublicResultsConsentVersion(requiredPublic || null);
        setUserCategory(data?.ligaCategory?.category || null);
        setUserVelo2Category(data?.velo2Category || null);
        setSpecialDivisions(data?.specialDivisions && typeof data.specialDivisions === 'object' ? data.specialDivisions : {});
        const policyOk = !!requiredPolicy && (data.dataPolicyVersion === requiredPolicy) && !!data.acceptedDataPolicy;
        const publicOk = !!requiredPublic && (data.publicResultsConsentVersion === requiredPublic) && !!data.acceptedPublicResults;
        setNeedsConsentUpdate(!(policyOk && publicOk));
        setProfileLoaded(true);
      } else {
        setIsRegistered(false);
        setHasSeenWelcomeModal(false);
        setNeedsConsentUpdate(false);
        setRequiredDataPolicyVersion(null);
        setRequiredPublicResultsConsentVersion(null);
        setUserCategory(null);
        setUserVelo2Category(null);
        setSpecialDivisions({});
        setProfileLoaded(true);
      }
    } catch (error) {
      console.error("Error fetching profile:", error);
      setIsRegistered(false);
      setHasSeenWelcomeModal(false);
      setNeedsConsentUpdate(false);
      setRequiredDataPolicyVersion(null);
      setRequiredPublicResultsConsentVersion(null);
      setUserCategory(null);
      setUserVelo2Category(null);
      setSpecialDivisions({});
      setProfileLoaded(true);
    }
  }, [queryClient]);

  const fetchClaims = useCallback(async (currentUser: User) => {
    try {
      const tokenResult = await currentUser.getIdTokenResult();
      setRealIsAdmin(tokenResult?.claims?.admin === true);
    } catch (error) {
      console.error("Error fetching token claims:", error);
      setRealIsAdmin(false);
    }
  }, []);

  useEffect(() => {
    const unsubscribe = onAuthStateChanged(auth, async (user) => {
      setAuthReady(true);
      if (user) {
        setLoading(true);
        setProfileLoaded(false);
        setUser(user);
        // Independent: run together so pages leave their spinners one round trip sooner.
        await Promise.all([fetchProfile(user), fetchClaims(user)]);
      } else {
        setUser(null);
        clearUserScopedQueries();
        setIsRegistered(false);
        setProfileLoaded(false);
        setRealIsAdmin(false);
        setIsImpersonating(false);
        setNeedsConsentUpdate(false);
        setHasSeenWelcomeModal(false);
        setRequiredDataPolicyVersion(null);
        setRequiredPublicResultsConsentVersion(null);
        setUserCategory(null);
        setUserVelo2Category(null);
        setSpecialDivisions({});
      }
      setLoading(false);
    });
    return () => unsubscribe();
  }, [fetchProfile, fetchClaims, clearUserScopedQueries]);

  useEffect(() => {
    if (loading) return;

    const publicRoutes = ['/', '/auth/zwift', '/info', '/historik', '/datapolitik', '/offentliggoerelse', '/register', '/schedule', '/point', '/routeplanner'];
    const isPublicRoute = publicRoutes.includes(pathname) || pathname.startsWith('/live') || pathname.startsWith('/nyheder');

    // Unauthenticated users can only access public routes.
    if (!user) {
      if (!isPublicRoute) router.push('/');
      return;
    }

    // Unregistered users must complete the registration flow.
    if (!isRegistered) {
      if (authIntent === 'register' && pathname !== '/register') {
        router.push('/register');
        return;
      }

      const allowedUnregistered = pathname === '/' || pathname === '/auth/zwift' || pathname === '/register' || pathname === '/info' || pathname === '/historik' || pathname === '/datapolitik' || pathname === '/offentliggoerelse' || pathname === '/schedule' || pathname === '/point' || pathname === '/routeplanner';
      if (!allowedUnregistered) {
        router.push('/register');
      }
      return;
    }

    // Registered users must update their consent if required.
    if (needsConsentUpdate) {
      const allowedConsent = pathname === '/consent' || pathname === '/datapolitik' || pathname === '/offentliggoerelse';
      if (!allowedConsent) {
        router.push('/consent');
      }
      return;
    }
  }, [loading, user, isRegistered, needsConsentUpdate, authIntent, pathname, router]);

  const refreshProfile = async () => {
    if (user) {
      await fetchProfile(user);
    }
  };

  const refreshClaims = async () => {
    if (user) {
      await user.getIdToken(true);
      await fetchClaims(user);
    }
  };

  const toggleImpersonation = useCallback(() => {
    if (realIsAdmin) {
      setIsImpersonating(prev => !prev);
    }
  }, [realIsAdmin]);

  const clearAuthIntent = useCallback(() => setAuthIntent(null), []);

  const signInWithGoogle = (intent?: 'login' | 'register') => {
    if (isInAppBrowser()) {
      // Google OAuth is blocked in WebViews (error 403 disallowed_useragent).
      showToast(
        'Login virker ikke i Facebook / Messengers browser. Åbn siden i Safari eller Chrome via menuen (⋮).',
        'error'
      );
      return;
    }
    // Call signInWithPopup synchronously (no await before it) so that the
    // window.open() inside Firebase fires within the user-gesture context.
    // Safari blocks popups that are opened after any async/microtask boundary.
    if (intent) setAuthIntent(intent);
    const provider = new GoogleAuthProvider();
    signInWithPopup(auth, provider)
      .then(() => {
        // Google login is being phased out: tell each Google rider once that
        // Zwift logs them into the same account.
        try {
          if (localStorage.getItem('zwiftLoginHintShown')) return;
          localStorage.setItem('zwiftLoginHintShown', '1');
        } catch {
          // storage unavailable: show the hint anyway
        }
        showToast('Tip: Næste gang kan du logge ind med Zwift – det er den samme konto.', 'info');
      })
      .catch((error) => {
        setAuthIntent(null);
        console.error("Error signing in with Google", error);
      });
  };

  // "Log ind med Zwift": a full-page redirect (not a popup), so it also works in
  // in-app browsers (Facebook / Messenger) where Google's popup is blocked.
  const signInWithZwift = useCallback(async (intent?: 'login' | 'register') => {
    try {
      const res = await fetch(`${API_URL}/auth/zwift/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ intent: intent || 'login' }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.url) throw new Error(data.message || 'Kunne ikke starte Zwift-login');
      window.location.href = data.url;
    } catch (error) {
      console.error('Error starting Zwift sign-in', error);
      showToast('Kunne ikke starte login med Zwift. Prøv igen.', 'error');
    }
  }, [showToast]);

  const completeZwiftSignIn = useCallback(async (customToken: string, intent?: 'login' | 'register' | null) => {
    if (intent) setAuthIntent(intent);
    await signInWithCustomToken(auth, customToken);
  }, []);

  const isZwiftOnlyLogin = !!user && user.providerData.length === 0;

  const logOut = useCallback(async () => {
    try {
      await firebaseSignOut(auth);
      setAuthIntent(null);
      setIsRegistered(false);
      setRealIsAdmin(false);
      setIsImpersonating(false);
      setNeedsConsentUpdate(false);
      setHasSeenWelcomeModal(false);
      setRequiredDataPolicyVersion(null);
      setRequiredPublicResultsConsentVersion(null);
      setUserCategory(null);
      setUserVelo2Category(null);
      setSpecialDivisions({});
      queryClient.removeQueries({ queryKey: ['notification-state'] });
      queryClient.removeQueries({ queryKey: ['profile-dr-verifications'] });
      queryClient.removeQueries({ queryKey: ['unread-news-anonymous'] });
      clearUserScopedQueries();
    } catch (error) {
      console.error("Error signing out", error);
    }
  }, [queryClient, clearUserScopedQueries]);

  const requestNotificationPermission = async () => {
    if (typeof window !== 'undefined' && 'Notification' in window) {
      try {
        const permission = await Notification.requestPermission();
        return permission === 'granted';
      } catch (error) {
        console.error("Error requesting notification permission:", error);
        return false;
      }
    }
    return false;
  };

  return (
    <AuthContext.Provider value={{
      user, userCategory, userVelo2Category, specialDivisions, loading, authReady, isRegistered, profileLoaded, isAdmin, needsConsentUpdate, hasSeenWelcomeModal,
      requiredDataPolicyVersion, requiredPublicResultsConsentVersion,
      authIntent, clearAuthIntent, signInWithGoogle, signInWithZwift, completeZwiftSignIn, isZwiftOnlyLogin, logOut, refreshProfile, refreshClaims,
      isImpersonating, toggleImpersonation, weightVerificationStatus,
      requestNotificationPermission
    }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);

'use client';

import Link from "next/link";
import Image from "next/image";
import { useAuth } from "@/lib/auth-context";
import { useNotifications } from "@/hooks/useNotifications";
import { useState, useEffect } from "react";
import { usePathname } from "next/navigation";
import SignInModal from "@/components/SignInModal";
import { shouldHideSiteChrome } from "@/components/layout/siteChrome";

function NavLink(props: React.ComponentProps<typeof Link>) {
    return <Link prefetch={false} {...props} />;
}

/**
 * `belowNav` (rider notices) sticks to the top together with the bar. The mobile
 * drawer and sign-in modal stay outside the sticky header, so its stacking
 * context doesn't trap them under other fixed elements.
 */
export default function Navbar({ belowNav }: { belowNav?: React.ReactNode }) {
    const [showSignIn, setShowSignIn] = useState(false);
    const { user, logOut, loading, isRegistered, needsConsentUpdate, isImpersonating, toggleImpersonation, isAdmin } = useAuth();
    const { weightNeedsAction, dualRecordingFlagged, stickyWattsFlagged, ghostWattsFlagged, hasUnreadNews } = useNotifications();
    const profileHasNotification = weightNeedsAction || dualRecordingFlagged || stickyWattsFlagged || ghostWattsFlagged;
    const avatarHasNotification = profileHasNotification || hasUnreadNews;
    const [isMenuOpen, setIsMenuOpen] = useState(false);
    const [isDrawerOpen, setIsDrawerOpen] = useState(false);
    const pathname = usePathname();
    const hideNavbar = shouldHideSiteChrome(pathname);

    // Close drawer when route changes
    useEffect(() => {
        setIsDrawerOpen(false);
        setIsMenuOpen(false);
    }, [pathname]);

    // Prevent scrolling when drawer is open
    useEffect(() => {
        if (isDrawerOpen) {
            document.body.style.overflow = 'hidden';
        } else {
            document.body.style.overflow = 'unset';
        }
        return () => {
            document.body.style.overflow = 'unset';
        };
    }, [isDrawerOpen]);


    const liveNavLink = { href: '/live-race', label: 'Live' };

    const authNavLinks = [
        liveNavLink,
        { href: '/info', label: 'Info' },
        { href: '/participants', label: 'Deltagere' },
        { href: '/schedule', label: 'Kalender' },
        { href: '/results', label: 'Resultater' },
        { href: '/stats', label: 'Statistik' },
        { href: '/historik', label: 'Historik' },
        { href: '/nyheder', label: 'Nyheder' },
    ];

    const publicNavLinks = [
        liveNavLink,
        { href: '/info', label: 'Info' },
        { href: '/point', label: 'Point' },
        { href: '/schedule', label: 'Kalender' },
        { href: '/historik', label: 'Historik' },
        { href: '/nyheder', label: 'Nyheder' },
    ];

    if (hideNavbar) return null;

    return (
        <>
            <div className="sticky top-0 z-40">
            <nav className="bg-primary text-white p-4 shadow-md">
                <div className="container mx-auto flex justify-between items-center">

                    <div className="flex items-center gap-4">
                        <div className="flex items-center gap-3">
                            <Image src="/DCU_logo_white.svg" alt="DCU Logo" width={36} height={36} priority />
                            <NavLink href="/" className="text-xl font-bold whitespace-nowrap">DCU E-serien</NavLink>
                        </div>
                    </div>

                    <div className="flex items-center gap-4">
                        {!loading && (
                            <>
                                {user ? (
                                    <div className="flex items-center gap-4">
                                        {/* Desktop Navigation Links */}
                                        {isRegistered && !needsConsentUpdate && (
                                            <div className="hidden xl:flex items-center gap-6">
                                                {authNavLinks.map(link => (
                                                    <NavLink
                                                        key={link.href}
                                                        href={link.href}
                                                        className={`hover:bg-white/10 px-3 py-2 rounded-md text-base transition-colors ${pathname === link.href ? 'text-white font-bold' : 'text-white/90 font-bold'
                                                            }`}
                                                    >
                                                        {link.href === '/nyheder' && hasUnreadNews ? (
                                                            <span className="relative inline-flex items-center">
                                                                {link.label}
                                                                <span className="absolute -top-1 -right-2.5 h-2 w-2 rounded-full bg-tertiary" />
                                                            </span>
                                                        ) : link.label}
                                                    </NavLink>
                                                ))}
                                            </div>
                                        )}

                                        {/* User Menu Dropdown (Desktop only) */}
                                        <div className="relative hidden xl:block">
                                            <button
                                                onClick={() => setIsMenuOpen(!isMenuOpen)}
                                                className="flex items-center gap-2 cursor-pointer hover:text-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-white rounded-full relative"
                                                aria-label="Brugermenu"
                                                aria-haspopup="menu"
                                                aria-expanded={isMenuOpen}
                                            >
                                                {user.photoURL ? (
                                                    <img
                                                        src={user.photoURL}
                                                        alt={user.displayName || 'User'}
                                                        className="w-8 h-8 rounded-full border border-slate-600"
                                                    />
                                                ) : (
                                                    <div
                                                        className="w-8 h-8 rounded-full bg-primary flex items-center justify-center"
                                                        role="img"
                                                        aria-label={user.displayName || user.email || 'User avatar'}
                                                    >
                                                        {user.email?.[0].toUpperCase()}
                                                    </div>
                                                )}
                                                {/* Notification Badge */}
                                                {avatarHasNotification && (
                                                    <span className="absolute -top-1 -right-1 flex h-3 w-3">
                                                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-tertiary opacity-75"></span>
                                                        <span className="relative inline-flex rounded-full h-3 w-3 bg-tertiary"></span>
                                                    </span>
                                                )}
                                            </button>

                                            {isMenuOpen && (
                                                <>
                                                    {/* Backdrop for dropdown click-away */}
                                                    <div
                                                        className="fixed inset-0 z-40"
                                                        onClick={() => setIsMenuOpen(false)}
                                                    />
                                                    <div className="absolute right-0 mt-2 w-48 bg-white text-slate-900 rounded shadow-lg py-1 z-50 animate-in fade-in zoom-in-95 duration-100">
                                                        <div className="px-4 py-2 border-b border-slate-100 text-sm font-medium truncate">
                                                            {user.displayName || user.email}
                                                        </div>
                                                        {/* Admin Impersonation Toggle - Only show if user has actual admin claim */}
                                                        {(isAdmin || isImpersonating) && (
                                                            <button
                                                                onClick={() => {
                                                                    toggleImpersonation();
                                                                    setIsMenuOpen(false);
                                                                }}
                                                                className={`block w-full text-left px-4 py-2 text-sm hover:bg-slate-50 border-b border-slate-100 ${isImpersonating ? 'text-tertiary font-bold' : 'text-primary'
                                                                    }`}
                                                            >
                                                                {isImpersonating ? 'Afslut brugervisning' : 'Vis som bruger'}
                                                            </button>
                                                        )}
                                                        <NavLink
                                                            href="/point"
                                                            className="block px-4 py-2 text-sm hover:bg-slate-50"
                                                            onClick={() => setIsMenuOpen(false)}
                                                        >
                                                            Point
                                                        </NavLink>
                                                        <NavLink
                                                            href="/register"
                                                            className="block px-4 py-2 text-sm hover:bg-slate-50"
                                                            onClick={() => setIsMenuOpen(false)}
                                                        >
                                                            Min Profil
                                                        </NavLink>
                                                        <NavLink
                                                            href="/verification"
                                                            className="block px-4 py-2 text-sm hover:bg-slate-50 flex items-center justify-between"
                                                            onClick={() => setIsMenuOpen(false)}
                                                        >
                                                            <span>Verifikation</span>
                                                            {profileHasNotification && (
                                                                <span className="h-2 w-2 rounded-full bg-tertiary"></span>
                                                            )}
                                                        </NavLink>
                                                        <button
                                                            onClick={() => {
                                                                logOut();
                                                                setIsMenuOpen(false);
                                                            }}
                                                            className="block w-full text-left px-4 py-2 text-sm text-red-600 hover:bg-slate-50"
                                                        >
                                                            Log ud
                                                        </button>
                                                    </div>
                                                </>
                                            )}
                                        </div>
                                    </div>
                                ) : (
                                    <div className="flex items-center gap-4">
                                        {publicNavLinks.map(link => (
                                            <NavLink
                                                key={link.href}
                                                href={link.href}
                                                className={`hidden xl:inline hover:bg-white/10 px-3 py-2 rounded-md text-base transition-colors ${pathname === link.href ? 'text-white font-bold' : 'text-white/90 font-bold'}`}
                                            >
                                                {link.label}
                                            </NavLink>
                                        ))}
                                        <button
                                            onClick={() => setShowSignIn(true)}
                                            className="hidden xl:inline cursor-pointer hover:bg-white/10 px-3 py-2 rounded-md text-base text-white/90 font-bold hover:text-white transition-colors"
                                        >
                                            Log ind
                                        </button>
                                    </div>
                                )}
                            </>
                        )}
                        {/* Mobile Menu Button */}
                        <button
                            onClick={() => setIsDrawerOpen(true)}
                            className="xl:hidden text-white p-2 hover:bg-white/10 rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-white"
                            aria-label="Åbn menu"
                            aria-expanded={isDrawerOpen}
                            aria-controls="mobile-menu"
                        >
                            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
                            </svg>
                        </button>
                    </div>
                </div>
            </nav>
            {belowNav}
            </div>

            {/* Mobile Side Drawer */}
            <>
                {/* Backdrop */}
                <div
                    className={`fixed inset-0 bg-black/50 z-40 transition-opacity duration-300 xl:hidden ${isDrawerOpen ? 'opacity-100 pointer-events-auto' : 'opacity-0 pointer-events-none'
                        }`}
                    onClick={() => setIsDrawerOpen(false)}
                />

                {/* Drawer Panel */}
                <div
                    id="mobile-menu"
                    role="dialog"
                    aria-label="Menu"
                    aria-hidden={!isDrawerOpen}
                    // invisible when closed, so its links are not reachable by Tab or a screen reader.
                    className={`fixed top-0 right-0 h-full w-64 bg-slate-900 text-white z-50 flex flex-col transform transition-[transform,visibility] duration-300 ease-in-out shadow-2xl xl:hidden ${isDrawerOpen ? 'translate-x-0 visible' : 'translate-x-full invisible'
                        }`}
                >
                    <div className="p-4 border-b border-slate-800 flex justify-between items-center flex-shrink-0">
                        <span className="font-bold text-lg">Menu</span>
                        <button
                            onClick={() => setIsDrawerOpen(false)}
                            className="text-slate-400 hover:text-white p-1"
                            aria-label="Luk menu"
                        >
                            <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                            </svg>
                        </button>
                    </div>

                    <div className="flex flex-col p-4 space-y-4 overflow-y-auto flex-1">


                        {user && isRegistered && !needsConsentUpdate && authNavLinks.map(link => (
                            <NavLink
                                key={link.href}
                                href={link.href}
                                className={`px-4 py-3 rounded-lg transition-colors flex items-center justify-between ${pathname === link.href
                                    ? 'bg-primary text-primary-foreground font-medium'
                                    : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                                    }`}
                                onClick={() => setIsDrawerOpen(false)}
                            >
                                <span>{link.label}</span>
                                {link.href === '/nyheder' && hasUnreadNews && (
                                    <span className="h-2 w-2 rounded-full bg-tertiary" />
                                )}
                            </NavLink>
                        ))}

                        {user ? (
                            <div className="border-t border-slate-800 pt-4 mt-4">
                                <NavLink
                                    href="/point"
                                    className="block px-4 py-3 text-slate-300 hover:bg-slate-800 hover:text-white rounded-lg"
                                    onClick={() => setIsDrawerOpen(false)}
                                >
                                    Point
                                </NavLink>
                                <NavLink
                                    href="/register"
                                    className="block px-4 py-3 text-slate-300 hover:bg-slate-800 hover:text-white rounded-lg"
                                    onClick={() => setIsDrawerOpen(false)}
                                >
                                    Min Profil
                                </NavLink>
                                <NavLink
                                    href="/verification"
                                    className="flex items-center justify-between px-4 py-3 text-slate-300 hover:bg-slate-800 hover:text-white rounded-lg"
                                    onClick={() => setIsDrawerOpen(false)}
                                >
                                    <span>Verifikation</span>
                                    {profileHasNotification && (
                                        <span className="h-2 w-2 rounded-full bg-tertiary" />
                                    )}
                                </NavLink>
                                <button
                                    onClick={() => {
                                        logOut();
                                        setIsDrawerOpen(false);
                                    }}
                                    className="w-full text-left px-4 py-3 text-red-400 hover:bg-slate-800 hover:text-red-300 rounded-lg"
                                >
                                    Log ud
                                </button>
                            </div>
                        ) : (
                            <div className="border-t border-slate-800 pt-4 mt-4">
                                {publicNavLinks.map(link => (
                                    <NavLink
                                        key={link.href}
                                        href={link.href}
                                        className={`block px-4 py-3 rounded-lg ${pathname === link.href ? 'bg-primary text-primary-foreground font-medium' : 'text-slate-300 hover:bg-slate-800 hover:text-white'}`}
                                        onClick={() => setIsDrawerOpen(false)}
                                    >
                                        {link.label}
                                    </NavLink>
                                ))}
                                <button
                                    onClick={() => {
                                        setShowSignIn(true);
                                        setIsDrawerOpen(false);
                                    }}
                                    className="w-full text-left px-4 py-3 text-white hover:bg-slate-800 rounded-lg font-bold"
                                >
                                    Log ind
                                </button>
                            </div>
                        )}
                    </div>
                </div>
            </>
            <SignInModal isOpen={showSignIn} onClose={() => setShowSignIn(false)} />
        </>
    );
}

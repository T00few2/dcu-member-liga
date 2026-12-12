/** Pages that show no site navbar or rider notices: live views and stream overlays. */
export function shouldHideSiteChrome(pathname: string | null | undefined): boolean {
    return pathname === '/live' || !!pathname?.startsWith('/live/') || !!pathname?.startsWith('/live-race/overlay');
}

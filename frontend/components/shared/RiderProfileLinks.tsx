/** Icons that open the rider on ZwiftRacing.app and ZwiftPower. */
export default function RiderProfileLinks({ zwiftId }: { zwiftId: string }) {
  return (
    <div className="flex items-center gap-3">
      <a
        href={`https://www.zwiftracing.app/riders/${zwiftId}`}
        target="_blank"
        rel="noopener noreferrer"
        className="text-purple-500 hover:text-purple-600 transition-colors"
        title="ZwiftRacing Profile"
      >
        <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <line x1="18" y1="20" x2="18" y2="10"></line>
          <line x1="12" y1="20" x2="12" y2="4"></line>
          <line x1="6" y1="20" x2="6" y2="14"></line>
        </svg>
      </a>
      <a
        href={`https://zwiftpower.com/profile.php?z=${zwiftId}`}
        target="_blank"
        rel="noopener noreferrer"
        className="text-orange-500 hover:text-orange-600 transition-colors"
        title="ZwiftPower Profile"
      >
        <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"></polygon>
        </svg>
      </a>
    </div>
  );
}

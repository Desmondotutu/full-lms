export function Footer() {
  return (
    <footer className="border-t border-neutral-200/70 py-4 px-8">
      <p className="text-xs text-neutral-400 text-center">
        &copy; {new Date().getFullYear()} AviatoLMS. All rights reserved.
      </p>
    </footer>
  );
}

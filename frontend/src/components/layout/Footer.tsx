export function Footer() {
  return (
    <footer className="border-t border-neutral-200 py-4 px-8 text-center">
      <p className="text-xs text-neutral-500">
        &copy; {new Date().getFullYear()} AviatoLMS. All rights reserved.
      </p>
    </footer>
  );
}

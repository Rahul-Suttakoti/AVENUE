import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

/** A one-line row of chips that swipes sideways, with arrows when there is more to see. */
export function ScrollStrip({ label, children }: { label: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState({ left: false, right: false });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      const left = el.scrollLeft > 4;
      const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 4;
      setMore((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
    };
    update();
    el.addEventListener("scroll", update, { passive: true });
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => {
      el.removeEventListener("scroll", update);
      observer.disconnect();
    };
  }, [children]);

  const scroll = (direction: number) =>
    ref.current?.scrollBy({ left: direction * ref.current.clientWidth * 0.8, behavior: "smooth" });

  return (
    <div className="scroll-strip">
      {more.left && (
        <button type="button" aria-label="Earlier" className="strip-arrow" onClick={() => scroll(-1)}>
          <ChevronLeft size={16} />
        </button>
      )}
      <div className="date-strip" role="group" aria-label={label} ref={ref}>
        {children}
      </div>
      {more.right && (
        <button type="button" aria-label="Later" className="strip-arrow" onClick={() => scroll(1)}>
          <ChevronRight size={16} />
        </button>
      )}
    </div>
  );
}

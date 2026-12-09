/** A record opened from a list (an invoice, a payment, a contact): in a large box over the list,
 * so nobody has to find their place in the list again. Its page heading becomes the box's. */

import { createContext, type ComponentChildren } from 'preact';
import { useContext, useEffect, useId, useRef, useState } from 'preact/hooks';

interface Head {
  title: string;
  intro?: string;
}

const InBox = createContext<((head: Head) => void) | null>(null);

/** Inside a record's box, a page heading gives the box its title (see ui.PageHeader). */
export function useBoxHead(): ((head: Head) => void) | null {
  return useContext(InBox);
}

export function RecordBox({ onClose, children }: { onClose: () => void; children: ComponentChildren }) {
  const box = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [head, setHead] = useState<Head>({ title: '' });
  useEffect(() => {
    const dialog = box.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog class="ui-modal box-record" ref={box} aria-labelledby={id}
            onCancel={(e) => {
              if (e.target !== box.current) return;
              e.preventDefault();
              onClose();
            }}>
      <header class="ui-modal__head">
        <div>
          <h2 id={id}>{head.title}</h2>
          {head.intro && <p class="ui-modal__intro">{head.intro}</p>}
        </div>
        <button type="button" class="ui-modal__close" aria-label="Close" onClick={onClose}>×</button>
      </header>
      <div class="ui-modal__body">
        <InBox.Provider value={setHead}>{children}</InBox.Provider>
      </div>
    </dialog>
  );
}

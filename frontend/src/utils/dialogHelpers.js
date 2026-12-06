let supportsDisplayTransition;

/**
 * Probe whether discrete `display` transitions actually animate
 * (Firefox parses `transition-behavior: allow-discrete` without animating `display`).
 */
export function canTransitionDisplay() {
  if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
  if (
    typeof window === 'undefined' ||
    !window.CSS?.supports?.('transition-behavior', 'allow-discrete') ||
    !document.body
  ) {
    return false;
  }
  const probe = document.createElement('div');
  probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;';
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = 'none';
  supportsDisplayTransition = getComputedStyle(probe).display === 'block';
  probe.remove();
  return supportsDisplayTransition;
}

export function supportsTopLayerExit() {
  return (
    typeof window !== 'undefined' &&
    Boolean(window.CSS?.supports?.('overlay', 'auto')) &&
    canTransitionDisplay()
  );
}

/**
 * Close a native <dialog>, animating exit via `data-closing` in browsers that
 * do not support `overlay` + discrete `display` transitions natively.
 */
export async function closeDialogAnimated(dialog) {
  if (!dialog || !dialog.open) return;
  if (!supportsTopLayerExit()) {
    dialog.setAttribute('data-closing', '');
    const animations = dialog.getAnimations?.({ subtree: true }) ?? [];
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 400)),
      ]);
    }
    if (!dialog.hasAttribute('data-closing')) return;
    dialog.removeAttribute('data-closing');
  }
  if (dialog.open) {
    dialog.close();
  }
}

/**
 * Light-dismiss fallback for browsers without native `<dialog closedby="any">` (e.g. Safari).
 * Requires both pointerdown and pointerup outside the dialog bounding box so text-selection
 * drags ending on the backdrop never accidentally close the dialog.
 */
export function attachLightDismissFallback(dialog, onOutsideDismiss) {
  if (
    !dialog ||
    typeof HTMLDialogElement === 'undefined' ||
    'closedBy' in HTMLDialogElement.prototype
  ) {
    return () => {};
  }

  const isOutside = (e) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };

  let pressedOutside = false;
  const onPointerDown = (e) => {
    pressedOutside = isOutside(e);
  };
  const onPointerUp = (e) => {
    if (pressedOutside && isOutside(e)) {
      pressedOutside = false;
      onOutsideDismiss();
    }
  };

  dialog.addEventListener('pointerdown', onPointerDown);
  dialog.addEventListener('pointerup', onPointerUp);
  return () => {
    dialog.removeEventListener('pointerdown', onPointerDown);
    dialog.removeEventListener('pointerup', onPointerUp);
  };
}

/**
 * Arrow-key + Home/End keyboard navigation for WAI-ARIA tablists (selection follows focus).
 */
export function handleTablistKeyDown(event, tabs, currentId, onSelect, tabRefs) {
  const idx = tabs.findIndex((t) => t.id === currentId);
  if (idx === -1) return;

  let nextIdx = null;
  if (event.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
  else if (event.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
  else if (event.key === 'Home') nextIdx = 0;
  else if (event.key === 'End') nextIdx = tabs.length - 1;

  if (nextIdx === null) return;
  event.preventDefault();
  const nextTab = tabs[nextIdx];
  onSelect(nextTab.id);
  const el = tabRefs.current?.[nextTab.id];
  if (el) {
    el.focus();
    el.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
  }
}

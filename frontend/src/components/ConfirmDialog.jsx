import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { attachLightDismissFallback, closeDialogAnimated } from '../utils/dialogHelpers';

export default function ConfirmDialog({
  open,
  title = 'Confirm action',
  message = '',
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  destructive = true,
  onConfirm,
  onCancel,
}) {
  const dialogRef = useRef(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.returnValue = '';
      dialog.showModal();
    } else if (!open && dialog.open) {
      closeDialogAnimated(dialog);
    }
  }, [open]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    const handleCancel = (e) => {
      e.preventDefault();
      onCancel?.();
    };

    const handleClose = () => {
      const value = dialog.returnValue;
      dialog.returnValue = '';
      if (value === 'confirm') {
        onConfirm?.();
      } else {
        onCancel?.();
      }
    };

    const detachLightDismiss = attachLightDismissFallback(dialog, () => onCancel?.());
    dialog.addEventListener('cancel', handleCancel);
    dialog.addEventListener('close', handleClose);

    return () => {
      detachLightDismiss();
      dialog.removeEventListener('cancel', handleCancel);
      dialog.removeEventListener('close', handleClose);
    };
  }, [onConfirm, onCancel]);

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog app-dialog--compact"
      closedby="any"
      aria-labelledby="confirm-dialog-title"
      aria-describedby="confirm-dialog-desc"
    >
      <div className="app-dialog__inner scroll-surface">
        <div className="app-dialog__header">
          <h1 id="confirm-dialog-title" className="app-dialog__title">
            {title}
          </h1>
          <button
            type="button"
            className="settings-drawer__close"
            onClick={() => onCancel?.()}
            aria-label="Close dialog"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <p id="confirm-dialog-desc" className="app-dialog__desc">
          {message}
        </p>

        <form method="dialog" className="app-dialog__actions">
          <button type="submit" value="cancel" className="btn-secondary" autoFocus>
            {cancelLabel}
          </button>
          <button
            type="submit"
            value="confirm"
            className={destructive ? 'btn-danger btn-primary--compact' : 'btn-primary btn-primary--compact'}
          >
            {confirmLabel}
          </button>
        </form>
      </div>
    </dialog>
  );
}

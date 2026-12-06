import { useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { attachLightDismissFallback, closeDialogAnimated } from '../utils/dialogHelpers';

export default function SaveStrategyModal({
  open,
  nameValue,
  onNameChange,
  onClose,
  onSave,
}) {
  const dialogRef = useRef(null);
  const inputRef = useRef(null);
  const [validationError, setValidationError] = useState('');

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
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
      setValidationError('');
      onClose();
    };

    const handleClose = () => {
      setValidationError('');
      if (open) onClose();
    };

    const detachLightDismiss = attachLightDismissFallback(dialog, () => {
      setValidationError('');
      onClose();
    });
    dialog.addEventListener('cancel', handleCancel);
    dialog.addEventListener('close', handleClose);
    return () => {
      detachLightDismiss();
      dialog.removeEventListener('cancel', handleCancel);
      dialog.removeEventListener('close', handleClose);
    };
  }, [open, onClose]);

  const handleSubmit = (e) => {
    e.preventDefault();
    const trimmed = nameValue.trim();
    if (!trimmed) {
      setValidationError('Please enter a strategy name.');
      inputRef.current?.focus();
      return;
    }
    setValidationError('');
    onSave(trimmed);
  };

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog app-dialog--compact"
      closedby="any"
      aria-labelledby="save-strategy-title"
      aria-describedby="save-strategy-desc"
    >
      <div className="app-dialog__inner scroll-surface">
        <div className="app-dialog__header">
          <h1 id="save-strategy-title" className="app-dialog__title">
            Save custom strategy
          </h1>
          <button
            type="button"
            className="settings-drawer__close"
            onClick={() => {
              setValidationError('');
              onClose();
            }}
            aria-label="Close save strategy dialog"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </div>

        <p id="save-strategy-desc" className="app-dialog__desc">
          Enter a name to store the current editor code in this browser. It will appear under Strategy template.
        </p>

        {/* Native form submission handles Enter safely with IME composition */}
        <form onSubmit={handleSubmit} noValidate>
          <div className="input-group">
            <label htmlFor="save-strategy-name">Strategy name</label>
            <input
              ref={inputRef}
              id="save-strategy-name"
              name="strategy_name"
              type="text"
              value={nameValue}
              onChange={(e) => {
                onNameChange(e.target.value);
                if (validationError && e.target.value.trim()) {
                  setValidationError('');
                }
              }}
              placeholder="e.g. My RSI breakout"
              required
              autoFocus
              aria-invalid={validationError ? 'true' : 'false'}
              aria-describedby={validationError ? 'save-strategy-error' : undefined}
            />
            {validationError && (
              <p id="save-strategy-error" className="field-error-msg" role="alert">
                {validationError}
              </p>
            )}
          </div>

          <div className="app-dialog__actions">
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setValidationError('');
                onClose();
              }}
            >
              Cancel
            </button>
            <button type="submit" className="btn-primary btn-primary--compact">
              Save
            </button>
          </div>
        </form>
      </div>
    </dialog>
  );
}

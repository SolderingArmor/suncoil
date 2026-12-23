//! What removed spenders spent on the day of their removal.
//!
//! `remove_spender` closes the `Spender` account, and with it the amount that was spent today.
//! If the owner adds the same spender again on that day, the daily limit still has to hold.
//! So the amount is kept in the treasury, behind its fields, as records of `RECORD_SIZE` bytes:
//! spender (32), day (`i64`, 8), spent (`u64`, 8). Records of earlier days are reused.
//!
//! The records are read in place and only by the instructions that need them, so their number
//! can never make `spend` or `withdraw` run out of memory or compute units.

use anchor_lang::prelude::*;

/// Bytes of one record.
pub const RECORD_SIZE: usize = 32 + 8 + 8;

fn read_u64(bytes: &[u8]) -> u64 {
    let mut buffer: [u8; 8] = [0; 8];
    buffer.copy_from_slice(bytes);
    u64::from_le_bytes(buffer)
}

fn record_spender(record: &[u8]) -> &[u8] {
    &record[..32]
}

fn record_day(record: &[u8]) -> i64 {
    read_u64(&record[32..40]) as i64
}

fn record_spent(record: &[u8]) -> u64 {
    read_u64(&record[40..48])
}

/// What `spender` had spent on the day `today` before being removed.
pub fn find_spent(records: &[u8], spender: &Pubkey, today: i64) -> u64 {
    for record in records.chunks_exact(RECORD_SIZE) {
        if record_day(record) == today && record_spender(record) == spender.as_ref() {
            return record_spent(record);
        }
    }

    0
}

/// Index of the record to write for `spender`; the number of records if a new one is needed.
///
/// An existing record of the spender comes first, so that there is never more than one.
pub fn find_slot(records: &[u8], spender: &Pubkey, today: i64) -> usize {
    let mut free_slot: Option<usize> = None;

    for (index, record) in records.chunks_exact(RECORD_SIZE).enumerate() {
        if record_spender(record) == spender.as_ref() {
            return index;
        }

        let is_free: bool = record_spent(record) == 0 || record_day(record) != today;
        if is_free && free_slot.is_none() {
            free_slot = Some(index);
        }
    }

    free_slot.unwrap_or(records.len() / RECORD_SIZE)
}

/// Writes one record.
pub fn write_record(record: &mut [u8], spender: &Pubkey, today: i64, spent: u64) {
    record[..32].copy_from_slice(spender.as_ref());
    record[32..40].copy_from_slice(&today.to_le_bytes());
    record[40..48].copy_from_slice(&spent.to_le_bytes());
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slots_are_reused_and_unique() {
        let first: Pubkey = Pubkey::new_unique();
        let second: Pubkey = Pubkey::new_unique();
        let third: Pubkey = Pubkey::new_unique();
        let mut records: Vec<u8> = vec![0; 2 * RECORD_SIZE];

        assert_eq!(find_slot(&records, &first, 0), 0);
        write_record(&mut records[..RECORD_SIZE], &first, 7, 10);
        assert_eq!(find_slot(&records, &second, 7), 1);
        write_record(&mut records[RECORD_SIZE..], &second, 7, 20);

        assert_eq!(find_spent(&records, &first, 7), 10);
        assert_eq!(find_spent(&records, &second, 7), 20);
        assert_eq!(find_spent(&records, &second, 8), 0);
        assert_eq!(find_spent(&records, &third, 7), 0);

        // Full today, free tomorrow; an own record wins over an earlier free one.
        assert_eq!(find_slot(&records, &third, 7), 2);
        assert_eq!(find_slot(&records, &third, 8), 0);
        assert_eq!(find_slot(&records, &second, 8), 1);
    }
}

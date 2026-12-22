//! The value types a program defines: `@struct`, `@account` and `Enum`
//! classes. These macros keep the generated definitions short.

/// A class with fields, encoded one after another.
#[macro_export]
macro_rules! structure {
    ($(#[$doc:meta])* $name:ident { $($field:ident: $type:ty,)* }) => {
        $(#[$doc])*
        #[derive(Clone, Copy, PartialEq)]
        pub struct $name {
            $(pub $field: $type,)*
        }

        impl $crate::Value for $name {
            const SIZE: usize = 0 $(+ <$type as $crate::Value>::SIZE)*;
            const ZERO: Self = $name { $($field: <$type as $crate::Value>::ZERO,)* };
            #[inline(always)]
            fn fill(&mut self, reader: &mut $crate::Reader) -> ::core::option::Option<()> {
                $($crate::Value::fill(&mut self.$field, reader)?;)*
                ::core::option::Option::Some(())
            }
            #[inline(always)]
            fn write(&self, writer: &mut $crate::Writer) {
                $($crate::Value::write(&self.$field, writer);)*
            }
        }
    };
}

/// An `Enum` class: one byte. `print` shows a variant as Python does.
#[macro_export]
macro_rules! enumeration {
    ($(#[$doc:meta])* $name:ident { $first:ident = $first_text:literal, $($variant:ident = $text:literal,)* }) => {
        $(#[$doc])*
        #[derive(Clone, Copy, PartialEq)]
        pub enum $name {
            $first,
            $($variant,)*
        }

        impl $crate::Value for $name {
            const SIZE: usize = 1;
            const ZERO: Self = $name::$first;
            #[inline(always)]
            fn fill(&mut self, reader: &mut $crate::Reader) -> ::core::option::Option<()> {
                let index = <u8 as $crate::Value>::read(reader)?;
                *self = *[$name::$first, $($name::$variant,)*].get(index as usize)?;
                ::core::option::Option::Some(())
            }
            #[inline(always)]
            fn write(&self, writer: &mut $crate::Writer) {
                writer.bytes(&[*self as u8]);
            }
        }

        impl $crate::Show for $name {
            fn show(&self, line: &mut $crate::Line) {
                line.text(match self {
                    $name::$first => $first_text,
                    $($name::$variant => $text,)*
                });
            }
        }
    };
}
